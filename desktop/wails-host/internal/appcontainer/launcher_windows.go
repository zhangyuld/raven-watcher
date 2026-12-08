// Package appcontainer starts Windows task processes with an isolated identity and job lifetime.
package appcontainer

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"unicode/utf16"
	"unsafe"

	"golang.org/x/sys/windows"
)

const (
	securityCapabilitiesAttribute = 0x00020009
	jobListAttribute              = 0x0002000d
)

var userenv = windows.NewLazySystemDLL("userenv.dll")

type securityCapabilities struct {
	SID          *windows.SID
	Capabilities *windows.SIDAndAttributes
	Count        uint32
	Reserved     uint32
}

// Profile is a temporary Windows identity. The caller owns the filesystem ACLs for its SID.
type Profile struct {
	name *uint16
	sid  *windows.SID
}

// NewProfile creates a distinct, network-isolated identity for a task.
func NewProfile() (*Profile, error) {
	var entropy [16]byte
	if _, err := rand.Read(entropy[:]); err != nil {
		return nil, err
	}
	name := windows.StringToUTF16Ptr("Raven.Task." + hex.EncodeToString(entropy[:]))
	var sid *windows.SID
	result, _, _ := userenv.NewProc("CreateAppContainerProfile").Call(
		uintptr(unsafe.Pointer(name)), uintptr(unsafe.Pointer(name)), uintptr(unsafe.Pointer(name)),
		0, 0, uintptr(unsafe.Pointer(&sid)))
	if int32(result) != 0 {
		return nil, fmt.Errorf("create AppContainer profile: HRESULT 0x%08x", uint32(result))
	}
	return &Profile{name: name, sid: sid}, nil
}

// SID returns the profile identity used when granting temporary file access.
func (profile *Profile) SID() *windows.SID { return profile.sid }

// Close removes the disposable profile after its processes and ACL leases have ended.
func (profile *Profile) Close() error {
	if profile.sid == nil {
		return nil
	}
	result, _, _ := userenv.NewProc("DeleteAppContainerProfile").Call(uintptr(unsafe.Pointer(profile.name)))
	if int32(result) != 0 {
		return fmt.Errorf("delete AppContainer profile: HRESULT 0x%08x", uint32(result))
	}
	windows.FreeSid(profile.sid)
	profile.sid = nil
	return nil
}

// Command identifies a real executable, its arguments, directory, and explicit environment.
type Command struct {
	Executable  string
	Arguments   []string
	Directory   string
	Environment []string
	Stdio       [3]*os.File
}

// Run creates the process in its Job Object before execution and reaps the tree on exit or cancellation.
func (profile *Profile) Run(ctx context.Context, command Command) (uint32, error) {
	if err := ctx.Err(); err != nil {
		return 0, err
	}
	if profile.sid == nil || !filepath.IsAbs(command.Executable) || !filepath.IsAbs(command.Directory) {
		return 0, fmt.Errorf("AppContainer requires a live profile and absolute executable and directory paths")
	}
	for _, variable := range command.Environment {
		if strings.ContainsRune(variable, 0) || !strings.ContainsRune(variable, '=') {
			return 0, fmt.Errorf("invalid AppContainer environment entry")
		}
	}
	executable, err := windows.UTF16PtrFromString(command.Executable)
	if err != nil {
		return 0, err
	}
	directory, err := windows.UTF16PtrFromString(command.Directory)
	if err != nil {
		return 0, err
	}
	arguments, err := windows.UTF16PtrFromString(windows.ComposeCommandLine(append([]string{command.Executable}, command.Arguments...)))
	if err != nil {
		return 0, err
	}
	job, err := windows.CreateJobObject(nil, nil)
	if err != nil {
		return 0, fmt.Errorf("create AppContainer job: %w", err)
	}
	defer windows.CloseHandle(job)
	limits := windows.JOBOBJECT_EXTENDED_LIMIT_INFORMATION{}
	limits.BasicLimitInformation.LimitFlags = windows.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
	if _, err = windows.SetInformationJobObject(job, windows.JobObjectExtendedLimitInformation,
		uintptr(unsafe.Pointer(&limits)), uint32(unsafe.Sizeof(limits))); err != nil {
		return 0, fmt.Errorf("configure AppContainer job: %w", err)
	}
	attrs, err := windows.NewProcThreadAttributeList(3)
	if err != nil {
		return 0, err
	}
	defer attrs.Delete()
	security := securityCapabilities{SID: profile.sid}
	if err = attrs.Update(securityCapabilitiesAttribute, unsafe.Pointer(&security), unsafe.Sizeof(security)); err != nil {
		return 0, err
	}
	if err = attrs.Update(jobListAttribute, unsafe.Pointer(&job), unsafe.Sizeof(job)); err != nil {
		return 0, err
	}
	startup := windows.StartupInfoEx{ProcThreadAttributeList: attrs.List()}
	startup.Cb = uint32(unsafe.Sizeof(startup))
	var handles []windows.Handle
	for _, file := range command.Stdio {
		if file == nil {
			continue
		}
		kind, err := windows.GetFileType(windows.Handle(file.Fd()))
		if err != nil || kind != windows.FILE_TYPE_PIPE {
			return 0, fmt.Errorf("AppContainer stdio must use pipes")
		}
		var handle windows.Handle
		if err := windows.DuplicateHandle(windows.CurrentProcess(), windows.Handle(file.Fd()),
			windows.CurrentProcess(), &handle, 0, true, windows.DUPLICATE_SAME_ACCESS); err != nil {
			return 0, fmt.Errorf("duplicate AppContainer stdio: %w", err)
		}
		defer windows.CloseHandle(handle)
		handles = append(handles, handle)
	}
	if len(handles) != 0 {
		if len(handles) != len(command.Stdio) {
			return 0, fmt.Errorf("provide all three AppContainer stdio streams or none")
		}
		if err := attrs.Update(windows.PROC_THREAD_ATTRIBUTE_HANDLE_LIST, unsafe.Pointer(&handles[0]),
			uintptr(len(handles))*unsafe.Sizeof(handles[0])); err != nil {
			return 0, err
		}
		startup.Flags |= windows.STARTF_USESTDHANDLES
		startup.StdInput, startup.StdOutput, startup.StdErr = handles[0], handles[1], handles[2]
	}
	block := utf16.Encode([]rune(strings.Join(command.Environment, "\x00") + "\x00\x00"))
	var process windows.ProcessInformation
	if err := windows.CreateProcess(executable, arguments, nil, nil, len(handles) != 0,
		windows.EXTENDED_STARTUPINFO_PRESENT|windows.CREATE_UNICODE_ENVIRONMENT|windows.CREATE_NO_WINDOW,
		&block[0], directory, &startup.StartupInfo, &process); err != nil {
		return 0, fmt.Errorf("launch inside AppContainer: %w", err)
	}
	windows.CloseHandle(process.Thread)
	defer windows.CloseHandle(process.Process)
	for {
		if err := ctx.Err(); err != nil {
			if terminate := windows.TerminateJobObject(job, 1); terminate != nil {
				return 0, fmt.Errorf("terminate AppContainer job: %w", terminate)
			}
			windows.WaitForSingleObject(process.Process, 5000)
			return 0, err
		}
		state, err := windows.WaitForSingleObject(process.Process, 50)
		if err != nil {
			return 0, err
		}
		if state == windows.WAIT_OBJECT_0 {
			var code uint32
			err := windows.GetExitCodeProcess(process.Process, &code)
			return code, err
		}
	}
}
