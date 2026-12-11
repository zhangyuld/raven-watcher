package main

import (
	"os"
	"unsafe"

	"golang.org/x/sys/windows"
)

const mainWindowClass = "RavenWatcherRemoteWindow"

// supportsNativeWindowCorners reports whether DWM supports rounded corners and border color.
func supportsNativeWindowCorners() bool {
	return windows.RtlGetVersion().BuildNumber >= 22000
}

// styleMainWindow uses native corners without setting a clipping region on the window.
func styleMainWindow() {
	if !supportsNativeWindowCorners() {
		return
	}
	user := windows.NewLazySystemDLL("user32.dll")
	find := user.NewProc("FindWindowW")
	class, err := windows.UTF16PtrFromString(mainWindowClass)
	if err != nil || find.Find() != nil {
		return
	}
	hwnd, _, _ := find.Call(uintptr(unsafe.Pointer(class)), 0)
	if hwnd == 0 {
		return
	}
	var pid uint32
	user.NewProc("GetWindowThreadProcessId").Call(hwnd, uintptr(unsafe.Pointer(&pid)))
	if pid != uint32(os.Getpid()) {
		return
	}
	dwm := windows.NewLazySystemDLL("dwmapi.dll").NewProc("DwmSetWindowAttribute")
	if dwm.Find() != nil {
		return
	}
	const cornerPreference, borderColor = 33, 34
	smallRadius, noBorder := uint32(3), uint32(0xfffffffe)
	dwm.Call(hwnd, cornerPreference, uintptr(unsafe.Pointer(&smallRadius)), unsafe.Sizeof(smallRadius))
	dwm.Call(hwnd, borderColor, uintptr(unsafe.Pointer(&noBorder)), unsafe.Sizeof(noBorder))
}
