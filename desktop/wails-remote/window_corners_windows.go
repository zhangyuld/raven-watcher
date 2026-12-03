package main

import (
	"context"
	"os"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

const mainWindowClass = "RavenWatcherRemoteWindow"

type cornerRect struct{ left, top, right, bottom int32 }

// roundMainWindow opts into system corners, with a small window region on older Windows.
func roundMainWindow(ctx context.Context) {
	user := windows.NewLazySystemDLL("user32.dll")
	find := user.NewProc("FindWindowW")
	class, err := windows.UTF16PtrFromString(mainWindowClass)
	if err != nil || find.Find() != nil {
		return
	}
	hwnd, _, _ := find.Call(uintptr(unsafe.Pointer(class)), 0)
	var pid uint32
	user.NewProc("GetWindowThreadProcessId").Call(hwnd, uintptr(unsafe.Pointer(&pid)))
	if hwnd == 0 || pid != uint32(os.Getpid()) {
		return
	}
	dwm := windows.NewLazySystemDLL("dwmapi.dll").NewProc("DwmSetWindowAttribute")
	if dwm.Find() == nil {
		const cornerPreference = 33
		smallRadius := uint32(3)
		if result, _, _ := dwm.Call(hwnd, cornerPreference, uintptr(unsafe.Pointer(&smallRadius)), 4); result == 0 {
			return
		}
	}
	go roundLegacyWindow(ctx, user, hwnd)
}

// roundLegacyWindow tracks size and maximization without subclassing Wails' window.
func roundLegacyWindow(ctx context.Context, user *windows.LazyDLL, hwnd uintptr) {
	getRect := user.NewProc("GetWindowRect")
	isZoomed := user.NewProc("IsZoomed")
	isIconic := user.NewProc("IsIconic")
	dpiForWindow := user.NewProc("GetDpiForWindow")
	hasDPI := dpiForWindow.Find() == nil
	setRegion := user.NewProc("SetWindowRgn")
	gdi := windows.NewLazySystemDLL("gdi32.dll")
	createRegion := gdi.NewProc("CreateRoundRectRgn")
	deleteRegion := gdi.NewProc("DeleteObject")
	var lastWidth, lastHeight, lastDiameter uintptr
	var wasMaximized bool
	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	for ctx.Err() == nil {
		var bounds cornerRect
		if ok, _, _ := getRect.Call(hwnd, uintptr(unsafe.Pointer(&bounds))); ok == 0 {
			return
		}
		minimized, _, _ := isIconic.Call(hwnd)
		maximized, _, _ := isZoomed.Call(hwnd)
		switch {
		case minimized != 0:
		case maximized != 0:
			if !wasMaximized {
				if result, _, _ := setRegion.Call(hwnd, 0, 1); result != 0 {
					wasMaximized = true
				}
			}
		default:
			width, height := uintptr(bounds.right-bounds.left), uintptr(bounds.bottom-bounds.top)
			diameter := uintptr(14)
			if hasDPI {
				if dpi, _, _ := dpiForWindow.Call(hwnd); dpi != 0 {
					diameter = 14 * dpi / 96
				}
			}
			if width > 0 && height > 0 && (wasMaximized || width != lastWidth || height != lastHeight || diameter != lastDiameter) {
				region, _, _ := createRegion.Call(0, 0, width, height, diameter, diameter)
				if region != 0 {
					if result, _, _ := setRegion.Call(hwnd, region, 1); result != 0 {
						lastWidth, lastHeight, lastDiameter, wasMaximized = width, height, diameter, false
					} else {
						deleteRegion.Call(region)
					}
				}
			}
		}
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}
