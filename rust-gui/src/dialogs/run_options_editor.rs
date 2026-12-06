use crate::theme;
use eframe::egui;
use serde::{Deserialize, Serialize};

#[derive(Clone, Deserialize, Serialize)]
pub struct RunOptions {
    pub shutdown_enabled: bool,
    pub shutdown_delay: u32,
    pub mute_enabled: bool,
    pub unmute_enabled: bool,
    pub close_running_enabled: bool,
    pub rerun_enabled: bool,
    #[serde(default)]
    pub rdp_enabled: bool,
    #[serde(default = "default_rdp_width")]
    pub rdp_width: u32,
    #[serde(default = "default_rdp_height")]
    pub rdp_height: u32,
    #[serde(skip)]
    rdp_custom: bool,
    pub notify_enabled: bool,
    pub email: String,
    pub smtp_host: String,
    pub smtp_port: String,
    pub auth_code: String,
}

fn default_rdp_width() -> u32 {
    2560
}

fn default_rdp_height() -> u32 {
    1440
}

impl RunOptions {
    pub fn form_defaults(&mut self) {
        if self.smtp_host.is_empty() {
            self.smtp_host = "smtp.qq.com".into();
        }
        if self.smtp_port.is_empty() {
            self.smtp_port = "465".into();
        }
    }

    pub fn show(&mut self, ui: &mut egui::Ui, shutdown_supported: bool) {
        crate::dialogs::common::form_section(ui, "运行前", |ui| {
            ui.checkbox(&mut self.close_running_enabled, "关闭残留脚本和游戏进程");
            ui.checkbox(&mut self.mute_enabled, "静音");
        });
        crate::dialogs::common::form_section(ui, "运行中", |ui| {
            ui.checkbox(&mut self.rerun_enabled, "重跑失败脚本");
            ui.checkbox(&mut self.rdp_enabled, "在 RDP 会话中运行")
                .on_hover_text("复用已登录会话，或打开本机远程桌面窗口");
            ui.horizontal(|ui| {
                ui.label("RDP 分辨率").on_hover_text("仅在新建连接时生效");
                let presets = [
                    (1280, 720),
                    (1600, 900),
                    (1920, 1080),
                    (1920, 1200),
                    (2560, 1440),
                    (3840, 2160),
                ];
                let size = (self.rdp_width, self.rdp_height);
                self.rdp_custom |= !presets.contains(&size);
                let label = if self.rdp_custom {
                    "自定义".to_owned()
                } else {
                    format!("{} × {}", size.0, size.1)
                };
                egui::ComboBox::from_id_salt("rdp-resolution")
                    .selected_text(label)
                    .show_ui(ui, |ui| {
                        for (w, h) in presets {
                            if ui
                                .selectable_label(
                                    !self.rdp_custom && size == (w, h),
                                    format!("{w} × {h}"),
                                )
                                .clicked()
                            {
                                (self.rdp_width, self.rdp_height) = (w, h);
                                self.rdp_custom = false;
                            }
                        }
                        if ui.selectable_label(self.rdp_custom, "自定义").clicked() {
                            self.rdp_custom = true;
                        }
                    });
            });
            if self.rdp_custom {
                ui.horizontal(|ui| {
                    ui.add(egui::DragValue::new(&mut self.rdp_width).range(640..=4096));
                    ui.label("×");
                    ui.add(egui::DragValue::new(&mut self.rdp_height).range(480..=4096));
                });
            }
        });
        crate::dialogs::common::form_section(ui, "运行后", |ui| {
            ui.checkbox(&mut self.unmute_enabled, "开启声音");
            ui.horizontal(|ui| {
                ui.checkbox(&mut self.shutdown_enabled, "自动关机");
                ui.add_enabled(
                    self.shutdown_enabled && shutdown_supported,
                    egui::DragValue::new(&mut self.shutdown_delay)
                        .range(0..=86400)
                        .suffix(" 秒"),
                );
            });
            if !shutdown_supported {
                ui.colored_label(theme::MUTED, "关机确认入口不可用，请关闭此项后运行。");
            }
        });
        crate::dialogs::common::form_section(ui, "邮件通知", |ui| {
            ui.checkbox(&mut self.notify_enabled, "运行结束后发送邮件通知");
            ui.add_enabled_ui(self.notify_enabled, |ui| {
                crate::dialogs::common::form_grid(ui, "mail-options", |ui| {
                    for (label, text, secret) in [
                        ("邮箱", &mut self.email, false),
                        ("授权码", &mut self.auth_code, true),
                        ("SMTP 主机", &mut self.smtp_host, false),
                        ("SMTP 端口", &mut self.smtp_port, false),
                    ] {
                        ui.label(label);
                        ui.add(crate::dialogs::common::text_input(text).password(secret));
                        ui.end_row();
                    }
                });
                ui.label(
                    egui::RichText::new("授权码留空保留已存凭据；仅首次或更换时填写。")
                        .size(12.0)
                        .color(theme::MUTED),
                );
            });
        });
    }
}
