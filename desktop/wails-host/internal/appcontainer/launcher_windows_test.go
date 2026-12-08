package appcontainer

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"testing"
	"time"

	"golang.org/x/sys/windows"
)

// TestWorkspaceIsolation requires permission to create a temporary Windows AppContainer profile.
func TestWorkspaceIsolation(t *testing.T) {
	root := os.Getenv("RAVEN_APPCONTAINER_TEST_ROOT")
	if root == "" {
		t.Skip("set RAVEN_APPCONTAINER_TEST_ROOT to a writable local directory")
	}
	fixture, err := os.MkdirTemp(root, "appcontainer-test-")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { os.RemoveAll(fixture) })
	fixture, err = filepath.EvalSymlinks(fixture)
	if err != nil {
		t.Fatal(err)
	}
	work := filepath.Join(fixture, "workspace")
	if err := os.Mkdir(work, 0700); err != nil {
		t.Fatal(err)
	}
	program := filepath.Join(fixture, "worker.exe")
	binary, err := os.ReadFile(os.Args[0])
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(program, binary, 0700); err != nil {
		t.Fatal(err)
	}
	outside := filepath.Join(fixture, "readonly.txt")
	if err := os.WriteFile(outside, []byte("read only"), 0600); err != nil {
		t.Fatal(err)
	}
	private := filepath.Join(fixture, "private.txt")
	if err := os.WriteFile(private, []byte("private"), 0600); err != nil {
		t.Fatal(err)
	}
	owner, err := windows.GetCurrentProcessToken().GetTokenUser()
	if err != nil {
		t.Fatal(err)
	}
	privateSecurity, err := windows.SecurityDescriptorFromString("D:P(A;;FA;;;" + owner.User.Sid.String() + ")")
	if err != nil {
		t.Fatal(err)
	}
	privateACL, _, err := privateSecurity.DACL()
	if err != nil {
		t.Fatal(err)
	}
	if err := windows.SetNamedSecurityInfo(private, windows.SE_FILE_OBJECT,
		windows.DACL_SECURITY_INFORMATION|windows.PROTECTED_DACL_SECURITY_INFORMATION, nil, nil, privateACL, nil); err != nil {
		t.Fatal(err)
	}
	profile, err := NewProfile()
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := profile.Close(); err != nil {
			t.Error(err)
		}
	})
	grantFixtureAccess(t, fixture, profile.SID(), windows.FILE_GENERIC_READ|windows.FILE_GENERIC_EXECUTE)
	grantFixtureAccess(t, work, profile.SID(), windows.FILE_GENERIC_READ|windows.FILE_GENERIC_WRITE|windows.FILE_GENERIC_EXECUTE|windows.DELETE)
	output := filepath.Join(work, "created.txt")
	arguments := []string{"-test.run=^TestIsolatedWorker$", "--", "check", outside, output, private}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	input, inputWriter, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer input.Close()
	inputWriter.Close()
	reader, outputWriter, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	var diagnostic []byte
	readDone := make(chan struct{})
	go func() {
		diagnostic, _ = io.ReadAll(reader)
		close(readDone)
	}()
	code, err := profile.Run(ctx, Command{Executable: program, Directory: work, Arguments: arguments,
		Environment: os.Environ(), Stdio: [3]*os.File{input, outputWriter, outputWriter}})
	outputWriter.Close()
	<-readDone
	if err != nil || code != 0 {
		t.Fatalf("workspace probe exit = %#x, error = %v, details: %s", code, err, diagnostic)
	}
	if content, err := os.ReadFile(output); err != nil || string(content) != "read only" {
		t.Fatalf("workspace output = %q, error = %v", content, err)
	}
	if content, err := os.ReadFile(outside); err != nil || string(content) != "read only" {
		t.Fatalf("external file changed: %q, %v", content, err)
	}
	stop, stopRunning := context.WithCancel(context.Background())
	defer stopRunning()
	childReader, childWriter, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer childReader.Close()
	defer childWriter.Close()
	go io.Copy(io.Discard, childReader)
	started := filepath.Join(work, "started.txt")
	done := make(chan error, 1)
	go func() {
		_, err := profile.Run(stop, Command{Executable: program, Directory: work,
			Arguments: []string{"-test.run=^TestIsolatedWorker$", "--", "wait", started}, Environment: os.Environ(),
			Stdio: [3]*os.File{input, childWriter, childWriter}})
		done <- err
	}()
	var descendant windows.Handle
	for {
		if data, err := os.ReadFile(started); err == nil && len(data) != 0 {
			pid, err := strconv.ParseUint(string(data), 10, 32)
			if err != nil {
				t.Fatal(err)
			}
			descendant, err = windows.OpenProcess(windows.SYNCHRONIZE, false, uint32(pid))
			if err != nil {
				t.Fatal(err)
			}
			defer windows.CloseHandle(descendant)
			break
		}
		select {
		case err := <-done:
			t.Fatalf("worker stopped before cancellation: %v", err)
		case <-ctx.Done():
			stopRunning()
			<-done
			t.Fatal("worker never started")
		case <-time.After(20 * time.Millisecond):
		}
	}
	stopRunning()
	if err := <-done; !errors.Is(err, context.Canceled) {
		t.Fatalf("cancelled worker returned %v", err)
	}
	if state, err := windows.WaitForSingleObject(descendant, 5000); err != nil || state != windows.WAIT_OBJECT_0 {
		t.Fatalf("descendant survived cancellation: wait = %#x, error = %v", state, err)
	}
}

// TestIsolatedWorker is the subprocess used to exercise native file access and inheritance.
func TestIsolatedWorker(t *testing.T) {
	for index, value := range os.Args {
		if value != "--" {
			continue
		}
		args := os.Args[index+1:]
		switch args[0] {
		case "check":
			content, err := os.ReadFile(args[1])
			if err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(args[2], content, 0600); err != nil {
				t.Fatal(err)
			}
			if _, err := os.ReadFile(args[3]); err == nil {
				t.Fatal("worker could read a protected fixture file")
			}
			child := exec.Command(os.Args[0], "-test.run=^TestIsolatedWorker$", "--", "deny", args[1])
			child.Stdin, child.Stdout, child.Stderr = os.Stdin, os.Stdout, os.Stderr
			if err := child.Run(); err != nil {
				t.Fatal(err)
			}
		case "deny":
			if err := os.WriteFile(args[1], []byte("unexpected"), 0600); err == nil {
				t.Fatal("descendant wrote to a read-only file")
			}
		case "wait":
			child := exec.Command(os.Args[0], "-test.run=^TestIsolatedWorker$", "--", "sleep")
			child.Stdin, child.Stdout, child.Stderr = os.Stdin, os.Stdout, os.Stderr
			if err := child.Start(); err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(args[1], []byte(strconv.Itoa(child.Process.Pid)), 0600); err != nil {
				t.Fatal(err)
			}
			time.Sleep(time.Minute)
		case "sleep":
			time.Sleep(time.Minute)
		default:
			t.Fatal(fmt.Errorf("unexpected worker action %q", args[0]))
		}
		return
	}
	t.Skip("worker-only subprocess")
}

// grantFixtureAccess grants the profile access only to the isolated test fixture.
func grantFixtureAccess(t *testing.T, path string, sid *windows.SID, access windows.ACCESS_MASK) {
	t.Helper()
	descriptor, err := windows.GetNamedSecurityInfo(path, windows.SE_FILE_OBJECT, windows.DACL_SECURITY_INFORMATION)
	if err != nil {
		t.Fatal(err)
	}
	dacl, _, err := descriptor.DACL()
	if err != nil {
		t.Fatal(err)
	}
	updated, err := windows.ACLFromEntries([]windows.EXPLICIT_ACCESS{{AccessPermissions: access, AccessMode: windows.GRANT_ACCESS,
		Inheritance: windows.SUB_CONTAINERS_AND_OBJECTS_INHERIT, Trustee: windows.TRUSTEE{
			TrusteeForm: windows.TRUSTEE_IS_SID, TrusteeValue: windows.TrusteeValueFromSID(sid),
		}}}, dacl)
	if err != nil {
		t.Fatal(err)
	}
	if err := windows.SetNamedSecurityInfo(path, windows.SE_FILE_OBJECT, windows.DACL_SECURITY_INFORMATION, nil, nil, updated, nil); err != nil {
		t.Fatal(err)
	}
}
