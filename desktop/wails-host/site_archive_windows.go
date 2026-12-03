package main

import (
	"bytes"
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"

	"golang.org/x/crypto/scrypt"
)

const siteArchiveMagic = "RAVEND01"
const siteArchiveFormat = "raven-site-v1"
const siteArchivePayloadLimit = 256 << 20
const siteArchiveLimit = 258 << 20
const siteManifestLimit = 8 << 20
const siteCredentialsLimit = 512000

type siteArchiveHeader struct {
	Format    int       `json:"format"`
	ID        string    `json:"id"`
	Version   string    `json:"version"`
	CreatedAt time.Time `json:"created_at"`
	Salt      string    `json:"salt"`
	IV        string    `json:"iv"`
}

type siteWorkspaceEntry struct {
	ID   string     `json:"id"`
	Size int        `json:"size"`
	Keys [][]string `json:"keys"`
}

type siteArchiveManifest struct {
	Format   string               `json:"format"`
	Registry accountRegistry      `json:"registry"`
	Entries  []siteWorkspaceEntry `json:"entries"`
}

type siteArchiveWorkspace struct {
	Zip         []byte
	Credentials map[string]string
}

type siteArchive struct {
	Header     siteArchiveHeader
	Registry   accountRegistry
	Workspaces map[string]siteArchiveWorkspace
}

var siteVersionPattern = regexp.MustCompile(`^[0-9]+\.[0-9]+\.[0-9]+$`)
var siteArchiveInvalid = errors.New("整站备份格式无效或资料不完整")

// siteEncryption derives the key using the format shared with Electron's site backup.
func siteEncryption(password string, salt []byte) (cipher.AEAD, error) {
	if !validSitePassword(password) {
		return nil, errors.New("迁移密码需为 12–1024 个字符")
	}
	key, err := scrypt.Key([]byte(password), salt, 32768, 8, 1, 32)
	if err != nil {
		return nil, err
	}
	defer clear(key)
	block, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	return cipher.NewGCM(block)
}

// validSitePassword uses the original archive's UTF-16 length limits.
func validSitePassword(password string) bool {
	if len(password) > 4096 {
		return false
	}
	length := len(utf16.Encode([]rune(password)))
	return length >= 12 && length <= 1024
}

// validSiteCredential uses the same UTF-16 length limits as the Electron archive.
func validSiteCredential(value string) bool {
	return len(utf16.Encode([]rune(value))) <= 4096 && strings.TrimSpace(strings.Trim(value, "\uFEFF")) != ""
}

// siteVersionSupported compares all numerical version components in order.
func siteVersionSupported(version string) bool {
	if !siteVersionPattern.MatchString(version) {
		return false
	}
	supported := strings.Split(applicationVersion, ".")
	for index, part := range strings.Split(version, ".") {
		current, _ := strconv.Atoi(supported[index])
		incoming, err := strconv.Atoi(part)
		if err != nil || incoming > current {
			return false
		}
		if incoming < current {
			return true
		}
	}
	return true
}

// splitSiteJSON reads one bounded length-prefixed JSON segment.
func splitSiteJSON(content []byte, limit int, value any) ([]byte, error) {
	if len(content) < 4 {
		return nil, siteArchiveInvalid
	}
	length := int(binary.BigEndian.Uint32(content[:4]))
	if length < 2 || length > limit || length > len(content)-4 || json.Unmarshal(content[4:4+length], value) != nil {
		return nil, siteArchiveInvalid
	}
	return content[4+length:], nil
}

// openSiteArchive authenticates metadata and data before exposing accounts or files to the caller.
func openSiteArchive(raw []byte, password string) (siteArchive, error) {
	var archive siteArchive
	if len(raw) < 32 || len(raw) > siteArchiveLimit || !bytes.HasPrefix(raw, []byte(siteArchiveMagic)) {
		return archive, siteArchiveInvalid
	}
	encrypted, err := splitSiteJSON(raw[len(siteArchiveMagic):], 4096, &archive.Header)
	if err != nil || len(encrypted) <= 16 {
		return archive, siteArchiveInvalid
	}
	header := archive.Header
	salt, saltErr := hex.DecodeString(header.Salt)
	iv, ivErr := hex.DecodeString(header.IV)
	if header.Format != 1 || !shortHex.MatchString(header.ID) || header.CreatedAt.IsZero() ||
		saltErr != nil || len(salt) != 16 || ivErr != nil || len(iv) != 12 {
		return archive, siteArchiveInvalid
	}
	gcm, err := siteEncryption(password, salt)
	if err != nil {
		return archive, err
	}
	aad := raw[12 : len(raw)-len(encrypted)]
	// Electron stores the GCM authentication tag ahead of its ciphertext.
	sealed := append(append(make([]byte, 0, len(encrypted)), encrypted[16:]...), encrypted[:16]...)
	plain, err := gcm.Open(sealed[:0], iv, sealed, aad)
	if err != nil {
		return archive, errors.New("迁移密码错误或数据包已损坏")
	}
	if !siteVersionSupported(header.Version) {
		clear(plain)
		return archive, errors.New("数据包版本不受支持，请升级应用")
	}
	var credentials map[string]string
	remainder, err := splitSiteJSON(plain, siteCredentialsLimit, &credentials)
	if err != nil || credentials == nil || len(remainder) > siteArchivePayloadLimit {
		clear(plain)
		return archive, siteArchiveInvalid
	}
	var manifest siteArchiveManifest
	files, err := splitSiteJSON(remainder, siteManifestLimit, &manifest)
	if err != nil || manifest.Format != siteArchiveFormat || len(manifest.Entries) != len(manifest.Registry.Accounts) ||
		!validAccountRegistry(manifest.Registry) {
		clear(plain)
		return archive, siteArchiveInvalid
	}
	workspaces, err := decodeSiteWorkspaces(manifest, files, credentials)
	if err != nil {
		clear(plain)
		return archive, err
	}
	archive.Registry, archive.Workspaces = manifest.Registry, workspaces
	return archive, nil
}

// decodeSiteWorkspaces pairs each validated account with its own archive and model keys.
func decodeSiteWorkspaces(manifest siteArchiveManifest, files []byte, credentials map[string]string) (map[string]siteArchiveWorkspace, error) {
	remaining := make(map[string]bool, len(manifest.Registry.Accounts))
	for _, account := range manifest.Registry.Accounts {
		remaining[account.ID] = true
	}
	workspaces := make(map[string]siteArchiveWorkspace, len(manifest.Entries))
	for _, entry := range manifest.Entries {
		if !remaining[entry.ID] || entry.Size < 0 || entry.Size > len(files) || entry.Keys == nil ||
			(entry.Size == 0 && (entry.ID == "legacy" || len(entry.Keys) != 0)) {
			return nil, siteArchiveInvalid
		}
		delete(remaining, entry.ID)
		keys := make(map[string]string, len(entry.Keys))
		for _, pair := range entry.Keys {
			if len(pair) != 2 {
				return nil, siteArchiveInvalid
			}
			id, token := pair[0], pair[1]
			value := credentials[token]
			if !connectionID.MatchString(id) || !shortHex.MatchString(token) || keys[id] != "" || !validSiteCredential(value) {
				return nil, siteArchiveInvalid
			}
			keys[id] = value
			delete(credentials, token)
		}
		workspaces[entry.ID] = siteArchiveWorkspace{Zip: files[:entry.Size:entry.Size], Credentials: keys}
		files = files[entry.Size:]
	}
	if len(files) != 0 || len(remaining) != 0 || len(credentials) != 0 {
		return nil, siteArchiveInvalid
	}
	return workspaces, nil
}

// appendSiteJSON appends one length-prefixed segment to the encrypted payload.
func appendSiteJSON(buffer []byte, value any, limit int) ([]byte, error) {
	raw, err := json.Marshal(value)
	if err != nil || len(raw) > limit {
		return nil, siteArchiveInvalid
	}
	return append(binary.BigEndian.AppendUint32(buffer, uint32(len(raw))), raw...), nil
}

// sealSiteArchive writes the same authenticated envelope and site manifest as Electron.
func sealSiteArchive(registry accountRegistry, workspaces map[string]siteArchiveWorkspace, password string) ([]byte, error) {
	if !validAccountRegistry(registry) || len(workspaces) != len(registry.Accounts) {
		return nil, siteArchiveInvalid
	}
	manifest := siteArchiveManifest{Format: siteArchiveFormat, Registry: registry}
	credentials := make(map[string]string)
	size := 0
	for _, account := range registry.Accounts {
		workspace, exists := workspaces[account.ID]
		if !exists || (len(workspace.Zip) == 0 && (account.ID == "legacy" || len(workspace.Credentials) != 0)) {
			return nil, siteArchiveInvalid
		}
		entry := siteWorkspaceEntry{ID: account.ID, Size: len(workspace.Zip), Keys: [][]string{}}
		size += entry.Size
		if size > siteArchivePayloadLimit {
			return nil, errors.New("整站压缩备份超过 256 MiB")
		}
		for id, key := range workspace.Credentials {
			if !connectionID.MatchString(id) || !validSiteCredential(key) {
				return nil, fmt.Errorf("账户 %s 有无效模型密钥", account.Username)
			}
			token, err := randomHex(16)
			if err != nil {
				return nil, err
			}
			credentials[token] = key
			entry.Keys = append(entry.Keys, []string{id, token})
		}
		manifest.Entries = append(manifest.Entries, entry)
	}
	keyBlock, err := appendSiteJSON(nil, credentials, siteCredentialsLimit)
	if err != nil {
		return nil, err
	}
	defer clear(keyBlock)
	manifestBlock, err := appendSiteJSON(nil, manifest, siteManifestLimit)
	if err != nil || len(manifestBlock)+size > siteArchivePayloadLimit {
		return nil, siteArchiveInvalid
	}
	plain := make([]byte, 0, len(keyBlock)+len(manifestBlock)+size+16)
	defer func() { clear(plain) }()
	plain = append(plain, keyBlock...)
	plain = append(plain, manifestBlock...)
	for _, entry := range manifest.Entries {
		plain = append(plain, workspaces[entry.ID].Zip...)
	}
	var salt [16]byte
	var iv [12]byte
	if _, err := rand.Read(salt[:]); err != nil {
		return nil, err
	}
	if _, err := rand.Read(iv[:]); err != nil {
		return nil, err
	}
	id, err := randomHex(16)
	if err != nil {
		return nil, err
	}
	header := siteArchiveHeader{1, id, applicationVersion, time.Now().UTC(), hex.EncodeToString(salt[:]), hex.EncodeToString(iv[:])}
	prefix, err := appendSiteJSON([]byte(siteArchiveMagic), header, 4096)
	if err != nil {
		return nil, err
	}
	gcm, err := siteEncryption(password, salt[:])
	if err != nil {
		return nil, err
	}
	sealed := gcm.Seal(plain[:0], iv[:], plain, prefix[12:])
	ciphertext, tag := sealed[:len(plain)], sealed[len(plain):]
	result := make([]byte, 0, len(prefix)+len(sealed))
	result = append(result, prefix...)
	result = append(result, tag...)
	return append(result, ciphertext...), nil
}
