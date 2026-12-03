package main

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"slices"
	"sync"
	"time"
)

const remoteSessionLifetime = 24 * time.Hour
const remoteSessionLimit = 32
const remoteSessionFileLimit = 32768

type remoteSessionRecord struct {
	Hash            string `json:"hash"`
	CSRF            string `json:"csrf"`
	Expires         int64  `json:"expires"`
	AccountID       string `json:"accountId"`
	AccountRevision string `json:"accountRevision"`
}

type remoteSessionState struct {
	Version int                   `json:"version"`
	Binding string                `json:"binding"`
	Records []remoteSessionRecord `json:"records"`
}

type remoteSessions struct {
	mu   sync.Mutex
	path string
	now  func() time.Time
}

// newRemoteSessions preserves the prior host's on-disk session format and absolute expiry.
func newRemoteSessions(directory string) *remoteSessions {
	return &remoteSessions{path: filepath.Join(directory, "remote-sessions.json"), now: time.Now}
}

// remoteSessionHash keeps reusable cookies out of the on-disk registry.
func remoteSessionHash(token string) string {
	value := sha256.Sum256([]byte(token))
	return hex.EncodeToString(value[:])
}

// validRemoteRecord checks the deadline, registry binding and account revision before use.
func validRemoteRecord(record remoteSessionRecord, registry accountRegistry, now int64) bool {
	if !longHex.MatchString(record.Hash) || !longHex.MatchString(record.CSRF) ||
		record.Expires <= now || record.Expires > now+remoteSessionLifetime.Milliseconds() {
		return false
	}
	return slices.ContainsFunc(registry.Accounts, func(account persistedAccount) bool {
		return account.ID == record.AccountID && account.Revision == record.AccountRevision
	})
}

// read loads only bounded records belonging to the active account registry. The caller holds mu.
func (sessions *remoteSessions) read(registry accountRegistry) (remoteSessionState, error) {
	empty := remoteSessionState{Version: 1, Binding: registry.Binding, Records: []remoteSessionRecord{}}
	if !longHex.MatchString(registry.Binding) {
		return empty, nil
	}
	file, err := os.Open(sessions.path)
	if os.IsNotExist(err) {
		return empty, nil
	}
	if err != nil {
		return empty, err
	}
	defer file.Close()
	raw, err := io.ReadAll(io.LimitReader(file, remoteSessionFileLimit+1))
	if err != nil {
		return empty, err
	}
	var saved remoteSessionState
	if len(raw) > remoteSessionFileLimit || json.Unmarshal(raw, &saved) != nil ||
		saved.Version != 1 || saved.Binding != registry.Binding || len(saved.Records) > remoteSessionLimit {
		return empty, nil
	}
	now := sessions.now().UnixMilli()
	for _, record := range saved.Records {
		if validRemoteRecord(record, registry, now) {
			empty.Records = append(empty.Records, record)
		}
	}
	return empty, nil
}

// issue commits an account-bound session before returning its cookie and CSRF token.
func (sessions *remoteSessions) issue(registry accountRegistry, account persistedAccount) (string, remoteSessionRecord, error) {
	sessions.mu.Lock()
	defer sessions.mu.Unlock()
	state, err := sessions.read(registry)
	if err != nil {
		return "", remoteSessionRecord{}, err
	}
	token, err := randomHex(32)
	if err != nil {
		return "", remoteSessionRecord{}, err
	}
	csrf, err := randomHex(32)
	if err != nil {
		return "", remoteSessionRecord{}, err
	}
	now := sessions.now().UnixMilli()
	record := remoteSessionRecord{
		Hash: remoteSessionHash(token), CSRF: csrf, Expires: now + remoteSessionLifetime.Milliseconds(),
		AccountID: account.ID, AccountRevision: account.Revision,
	}
	if len(state.Records) == remoteSessionLimit {
		state.Records = state.Records[1:]
	}
	state.Records = append(state.Records, record)
	if err := writeStateFile(sessions.path, state); err != nil {
		return "", remoteSessionRecord{}, err
	}
	return token, record, nil
}

// lookup rejects expired or revoked sessions without sliding the expiration.
func (sessions *remoteSessions) lookup(registry accountRegistry, token string) (remoteSessionRecord, bool) {
	if !longHex.MatchString(token) {
		return remoteSessionRecord{}, false
	}
	sessions.mu.Lock()
	defer sessions.mu.Unlock()
	state, err := sessions.read(registry)
	if err != nil {
		return remoteSessionRecord{}, false
	}
	hash := remoteSessionHash(token)
	for _, record := range state.Records {
		if record.Hash == hash {
			return record, true
		}
	}
	return remoteSessionRecord{}, false
}

// revoke publishes logout before acknowledging it to the remote client.
func (sessions *remoteSessions) revoke(registry accountRegistry, token string) error {
	sessions.mu.Lock()
	defer sessions.mu.Unlock()
	state, err := sessions.read(registry)
	if err != nil {
		return err
	}
	hash := remoteSessionHash(token)
	state.Records = slices.DeleteFunc(state.Records, func(record remoteSessionRecord) bool { return record.Hash == hash })
	return writeStateFile(sessions.path, state)
}
