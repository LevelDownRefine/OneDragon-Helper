//! Native script picker. Cancellation does not change the form.
use std::sync::mpsc::{self, Receiver, TryRecvError};

#[derive(Clone, Copy)]
pub enum FileKind {
    Directory,
    Script,
    ScriptOrShortcut,
    Zip,
    Wallpaper,
}

pub struct FilePicker {
    receiver: Receiver<Result<Option<String>, String>>,
    pub kind: FileKind,
}

impl FilePicker {
    pub fn start(ctx: eframe::egui::Context, kind: FileKind) -> Self {
        let (sender, receiver) = mpsc::channel();
        std::thread::spawn(move || {
            let _ = sender.send(pick(kind));
            ctx.request_repaint();
        });
        Self { receiver, kind }
    }

    pub fn poll(&self) -> Option<Result<Option<String>, String>> {
        match self.receiver.try_recv() {
            Ok(result) => Some(result),
            Err(TryRecvError::Empty) => None,
            Err(TryRecvError::Disconnected) => Some(Err("文件选择窗口意外退出".into())),
        }
    }
}

#[cfg(windows)]
fn pick(kind: FileKind) -> Result<Option<String>, String> {
    use windows_sys::Win32::UI::Controls::Dialogs::{
        CommDlgExtendedError, GetOpenFileNameW, OFN_DONTADDTORECENT, OFN_FILEMUSTEXIST,
        OFN_NOCHANGEDIR, OFN_PATHMUSTEXIST, OPENFILENAMEW,
    };
    let filter: Vec<u16> = match kind {
        FileKind::Directory => return pick_directory(),
        FileKind::ScriptOrShortcut => "脚本和快捷方式\0*.exe;*.bat;*.py;*.lnk\0所有文件\0*.*\0\0",
        FileKind::Script => "脚本文件\0*.exe;*.bat;*.cmd;*.py\0所有文件\0*.*\0\0",
        FileKind::Zip => "配置备份\0*.zip\0\0",
        FileKind::Wallpaper => {
            "图片和视频壁纸\0*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.mp4;*.webm;*.mkv;*.mov\0\0"
        }
    }
    .encode_utf16()
    .collect();
    let title: Vec<u16> = (match kind {
        FileKind::Zip => "选择配置备份",
        FileKind::Wallpaper => "选择图片或视频壁纸",
        _ => "选择脚本",
    })
    .encode_utf16()
    .chain(Some(0))
    .collect();
    let mut buffer = vec![0_u16; 32768];
    let mut dialog = OPENFILENAMEW {
        lStructSize: std::mem::size_of::<OPENFILENAMEW>() as u32,
        lpstrFilter: filter.as_ptr(),
        nFilterIndex: 1,
        lpstrFile: buffer.as_mut_ptr(),
        nMaxFile: buffer.len() as u32,
        lpstrTitle: title.as_ptr(),
        Flags: OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_DONTADDTORECENT,
        ..Default::default()
    };
    // The dialog owns no buffer; all pointers remain valid until it closes.
    if unsafe { GetOpenFileNameW(&mut dialog) } == 0 {
        let error = unsafe { CommDlgExtendedError() };
        return if error == 0 {
            Ok(None)
        } else {
            Err(format!("文件选择失败：{error}"))
        };
    }
    let length = buffer
        .iter()
        .position(|value| *value == 0)
        .unwrap_or(buffer.len());
    String::from_utf16(&buffer[..length])
        .map(Some)
        .map_err(|error| error.to_string())
}

#[cfg(not(windows))]
fn pick(_kind: FileKind) -> Result<Option<String>, String> {
    Err("当前系统请直接粘贴文件路径".into())
}

#[cfg(windows)]
fn pick_directory() -> Result<Option<String>, String> {
    use windows_sys::Win32::{
        System::Com::{COINIT_APARTMENTTHREADED, CoInitializeEx, CoTaskMemFree, CoUninitialize},
        UI::Shell::{
            BIF_EDITBOX, BIF_NEWDIALOGSTYLE, BIF_RETURNONLYFSDIRS, BROWSEINFOW, GPFIDL_DEFAULT,
            SHBrowseForFolderW, SHGetPathFromIDListEx,
        },
    };
    let title: Vec<u16> = "选择脚本安装或解压目录"
        .encode_utf16()
        .chain(Some(0))
        .collect();
    let mut display = [0u16; 260];
    let options = BROWSEINFOW {
        lpszTitle: title.as_ptr(),
        pszDisplayName: display.as_mut_ptr(),
        ulFlags: BIF_EDITBOX | BIF_NEWDIALOGSTYLE | BIF_RETURNONLYFSDIRS,
        ..Default::default()
    };
    // The picker runs on a dedicated thread. Release the PIDL before leaving its apartment.
    unsafe {
        let hr = CoInitializeEx(std::ptr::null(), COINIT_APARTMENTTHREADED as u32);
        if hr < 0 {
            return Err(format!("无法打开目录选择窗口：{hr:#x}"));
        }
        let item = SHBrowseForFolderW(&options);
        if item.is_null() {
            CoUninitialize();
            return Ok(None);
        }
        let mut path = vec![0u16; 32768];
        let ok = SHGetPathFromIDListEx(item, path.as_mut_ptr(), path.len() as u32, GPFIDL_DEFAULT);
        CoTaskMemFree(item.cast());
        CoUninitialize();
        if ok == 0 {
            return Err("无法读取所选目录".into());
        }
        let end = path.iter().position(|&c| c == 0).unwrap_or(path.len());
        String::from_utf16(&path[..end])
            .map(Some)
            .map_err(|e| e.to_string())
    }
}
