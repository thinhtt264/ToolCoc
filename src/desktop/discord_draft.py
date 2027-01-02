"""Prepare a forum draft through Discord Desktop's visible Windows controls."""

from __future__ import annotations

import base64
import os
import subprocess
import sys
from pathlib import Path


def prepare_draft(archive: Path, body: str) -> None:
    if sys.platform != "win32":
        raise OSError("Tính năng chuẩn bị bài nháp Discord cần Windows.")
    if not archive.is_file():
        raise FileNotFoundError(archive)
    os.startfile("discord://-/channels/1588754830988673240/1588761651946201160")
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / (
        "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    command = base64.b64encode(_PREPARE_DRAFT.encode("utf-16-le")).decode("ascii")
    try:
        result = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-STA", "-EncodedCommand", command],
            env={**os.environ, "TOOLCOC_REPORT_FILE": str(archive), "TOOLCOC_REPORT_BODY": body},
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=55,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise OSError("Hết thời gian chuẩn bị bản nháp trong Discord Desktop.") from error
    if result.returncode or result.stdout.strip() != "OK":
        raise OSError(result.stdout.strip() or "Không chuẩn bị được bản nháp Discord Desktop.")


prepare_campaign_draft = prepare_draft


_PREPARE_DRAFT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
try {
    Add-Type -AssemblyName @('UIAutomationClient', 'UIAutomationTypes', 'System.Windows.Forms')
    $windowInterop = @'
using System;
using System.Runtime.InteropServices;
public static class ToolCocDiscordWindow {
    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();
}
'@
    Add-Type -TypeDefinition $windowInterop
    $uia = [System.Windows.Automation.AutomationElement]
    $scope = [System.Windows.Automation.TreeScope]::Descendants
    $button = [System.Windows.Automation.ControlType]::Button
    $edit = [System.Windows.Automation.ControlType]::Edit
    $combo = [System.Windows.Automation.ControlType]::ComboBox
    $menuItem = [System.Windows.Automation.ControlType]::MenuItem
    $name = $uia::NameProperty
    $invoke = [System.Windows.Automation.InvokePattern]::Pattern
    $value = [System.Windows.Automation.ValuePattern]::Pattern
    $text = [System.Windows.Automation.TextPattern]::Pattern

    function Find-Control($parent, $property, $labels, $types = @()) {
        if ($null -eq $parent) { return $null }
        $names = @($labels | ForEach-Object {
            [System.Windows.Automation.PropertyCondition]::new(
                $property, $_, [System.Windows.Automation.PropertyConditionFlags]::IgnoreCase)
        })
        $condition = if ($names.Count -eq 1) { $names[0] } else {
            [System.Windows.Automation.OrCondition]::new(
                [System.Windows.Automation.Condition[]]$names)
        }
        foreach ($control in $parent.FindAll($scope, $condition)) {
            if ($control.Current.IsEnabled -and -not $control.Current.IsOffscreen -and
                ($types.Count -eq 0 -or $types -contains $control.Current.ControlType)) {
                return $control
            }
        }
        return $null
    }

    function Wait-For($read, $seconds, $errorMessage) {
        $clock = [System.Diagnostics.Stopwatch]::StartNew()
        do {
            try { $result = & $read } catch [System.Windows.Automation.ElementNotAvailableException] {
                $result = $null
            }
            if ($null -ne $result) { return $result }
            Start-Sleep -Milliseconds 200
        } while ($clock.Elapsed.TotalSeconds -lt $seconds)
        throw $errorMessage
    }

    function Get-DiscordWindow {
        $handle = [ToolCocDiscordWindow]::GetForegroundWindow()
        if ($handle -eq [IntPtr]::Zero) { return $null }
        $window = $uia::FromHandle($handle)
        $process = Get-Process -Id $window.Current.ProcessId -ErrorAction SilentlyContinue
        if ($process.ProcessName -in @('Discord', 'DiscordPTB', 'DiscordCanary')) { return $window }
        return $null
    }

    function Invoke-Control($control) {
        $pattern = $null
        if (-not $control.TryGetCurrentPattern($invoke, [ref]$pattern)) {
            throw 'Discord không mở được điều khiển đã chọn.'
        }
        $pattern.Invoke()
    }

    function Read-ControlText($control) {
        $pattern = $null
        if ($control.TryGetCurrentPattern($text, [ref]$pattern)) {
            return $pattern.DocumentRange.GetText(512).Trim()
        }
        if ($control.TryGetCurrentPattern($value, [ref]$pattern)) {
            return $pattern.Current.Value.Trim()
        }
        return $null
    }

    $newPostNames = @('New Post', 'Create Post', 'Bài đăng mới', 'Tạo bài đăng')
    $titleNames = @('Title', 'Post title', 'Enter a title', 'Enter a title...',
        'Tiêu đề', 'Nhập tiêu đề', 'Nhập tiêu đề...')
    $bodyNames = @('Message', 'Message body', 'Post content', 'Add a message',
        'Add a message...', 'Write a message', 'Write a message...', 'Nội dung', 'Tin nhắn',
        'Thêm tin nhắn', 'Thêm tin nhắn...')
    $attachmentNames = @('Upload a File', 'Add Attachment', 'Add Attachments', 'Attach File',
        'Add Files', 'Add Media', 'Upload Media', 'Upload Files', 'Upload Image', 'Tải tệp lên', 'Thêm tệp',
        'Đính kèm tệp', 'Tải hình ảnh lên')
    $window = Wait-For { Get-DiscordWindow } 10 'Hãy mở và đăng nhập Discord Desktop.'
    $newPost = Wait-For {
        Find-Control $window $name $newPostNames @($button)
    } 8 'Discord chưa hiển thị nút Bài đăng mới trong forum báo lỗi.'
    if ($null -ne (Find-Control $window $name $titleNames @($edit))) {
        throw 'Discord đang có bài nháp mở. Hãy đóng bài nháp đó trước khi thử lại.'
    }
    Invoke-Control $newPost
    $title = Wait-For {
        Find-Control $window $name $titleNames @($edit)
    } 6 'Không tìm thấy ô tiêu đề trong bản nháp Discord.'
    $editor = Wait-For {
        Find-Control $window $name $bodyNames @($edit, [System.Windows.Automation.ControlType]::Document)
    } 5 'Không tìm thấy ô nội dung trong bản nháp Discord.'
    $existingTitle = Read-ControlText $title
    $existingBody = Read-ControlText $editor
    if (($existingTitle -and $existingTitle -notin $titleNames) -or
        ($existingBody -and $existingBody -notin $bodyNames)) {
        throw 'Bản nháp Discord đã có nội dung. Hãy lưu hoặc đóng bài nháp đó trước khi thử lại.'
    }
    if ($null -eq (Get-DiscordWindow)) { throw 'Cửa sổ Discord không còn ở phía trước.' }
    $editor.SetFocus()
    if (-not [System.Windows.Automation.Automation]::Compare($uia::FocusedElement, $editor)) {
        throw 'Không đặt được con trỏ trong ô nội dung Discord.'
    }
    $clipboard = [System.Windows.Forms.Clipboard]
    $previous = $clipboard::GetDataObject()
    try {
        $clipboard::SetText($env:TOOLCOC_REPORT_BODY)
        [System.Windows.Forms.SendKeys]::SendWait('^v')
        Start-Sleep -Milliseconds 350
    } finally {
        if ($clipboard::GetText() -eq $env:TOOLCOC_REPORT_BODY) {
            if ($null -eq $previous) { $clipboard::Clear() } else {
                $clipboard::SetDataObject($previous, $true)
            }
        }
    }

    $attach = Wait-For {
        Find-Control $window $name $attachmentNames @($button, $menuItem)
    } 5 'Không tìm thấy nút đính kèm trong bản nháp Discord.'
    Invoke-Control $attach
    $menu = @{ Invoked = $false }
    $fileName = Wait-For {
        $dialog = Get-DiscordWindow
        if ($null -ne $dialog -and $dialog.Current.NativeWindowHandle -ne
            $window.Current.NativeWindowHandle -and $dialog.Current.ClassName -eq '#32770') {
            $field = Find-Control $dialog $uia::AutomationIdProperty @('1148', '1001') @($edit, $combo)
            $pattern = $null
            if ($null -ne $field -and $field.TryGetCurrentPattern($value, [ref]$pattern)) {
                return $pattern
            }
        } elseif (-not $menu.Invoked) {
            $upload = Find-Control $window $name $attachmentNames @($menuItem)
            if ($null -ne $upload) {
                Invoke-Control $upload
                $menu.Invoked = $true
            }
        }
    } 6 'Discord chưa mở hộp thoại chọn tệp.'
    $fileName.SetValue($env:TOOLCOC_REPORT_FILE)
    $dialog = Get-DiscordWindow
    if ($null -eq $dialog -or $dialog.Current.ClassName -ne '#32770' -or
        $dialog.Current.NativeWindowHandle -eq $window.Current.NativeWindowHandle) {
        throw 'Hộp thoại chọn tệp Discord đã đóng.'
    }
    $open = Find-Control $dialog $uia::AutomationIdProperty @('1') @($button)
    if ($null -eq $open) { throw 'Không tìm thấy nút Mở trong hộp thoại chọn tệp.' }
    Invoke-Control $open

    $leaf = [System.IO.Path]::GetFileName($env:TOOLCOC_REPORT_FILE)
    $null = Wait-For {
        Find-Control $window $name @($leaf, "Remove $leaf", "Remove attachment $leaf", "Xóa $leaf")
    } 6 'Chưa xác nhận được ZIP đã xuất hiện trong bản nháp Discord.'
    $title = Find-Control $window $name $titleNames @($edit)
    if ($null -ne $title -and $null -ne (Get-DiscordWindow)) { $title.SetFocus() }
    Write-Output 'OK'
} catch {
    Write-Output $_.Exception.Message
    exit 1
}
"""
