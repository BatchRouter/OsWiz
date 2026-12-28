use super::*;
use std::io::Write;

const INK: Color32 = Color32::from_rgb(19, 35, 60);
const SUB: Color32 = Color32::from_rgb(77, 96, 121);
const BLUE: Color32 = Color32::from_rgb(26, 87, 211);
const LIGHT: Color32 = Color32::from_rgb(235, 242, 255);
const BORDER: Color32 = Color32::from_rgb(216, 225, 238);
const DARK: Color32 = Color32::from_rgb(20, 31, 50);
const WHITE: Color32 = Color32::WHITE;

fn text(s: impl Into<String>, size: f32, color: Color32) -> RichText {
    RichText::new(s).size(size).color(color)
}
fn card() -> Frame {
    Frame::new()
        .fill(WHITE)
        .stroke(Stroke::new(1_f32, BORDER))
        .corner_radius(14)
        .inner_margin(20)
}
fn button(ui: &mut Ui, label: &str, primary: bool) -> bool {
    let b = Button::new(text(label, 14., if primary { WHITE } else { INK }).strong())
        .fill(if primary { BLUE } else { WHITE })
        .corner_radius(8)
        .stroke(Stroke::new(1_f32, if primary { BLUE } else { BORDER }));
    ui.add_sized([145., 40.], b).clicked()
}
fn field(ui: &mut Ui, label: &str, i: &mut usize, values: &[(&str, &str)]) {
    ui.label(text(label, 13., SUB).strong());
    ui.add_space(3.);
    ComboBox::from_id_salt(label)
        .width(ui.available_width())
        .selected_text(text(values[*i].0, 15., INK))
        .show_ui(ui, |ui| {
            for (n, item) in values.iter().enumerate() {
                ui.selectable_value(i, n, text(item.0, 15., INK));
            }
        });
}

fn mark(ui: &mut Ui) {
    let (r, _) = ui.allocate_exact_size(vec2(32., 32.), Sense::hover());
    let p = ui.painter();
    p.rect_filled(r, 9, BLUE);
    let at = |x: f32, y: f32| r.min + vec2(x, y);
    for (i, c) in [
        Color32::from_rgb(131, 181, 255),
        Color32::from_rgb(186, 221, 255),
        WHITE,
    ]
    .into_iter()
    .enumerate()
    {
        let y = 20. - i as f32 * 4.5;
        p.add(Shape::convex_polygon(
            vec![at(5., y), at(16., y - 5.5), at(27., y), at(16., y + 5.5)],
            c,
            Stroke::NONE,
        ));
    }
}

impl Setup {
    pub fn draw(&mut self, ui: &mut Ui) {
        if self.controlling {
            self.control_panel(ui);
            return;
        }
        let style = ui.style_mut();
        style.visuals.override_text_color = Some(INK);
        style.visuals.extreme_bg_color = WHITE;
        style.visuals.widgets.inactive.bg_fill = WHITE;
        style.visuals.widgets.inactive.weak_bg_fill = WHITE;
        style.visuals.widgets.inactive.bg_stroke = Stroke::new(1_f32, BORDER);
        style.visuals.widgets.inactive.fg_stroke = Stroke::new(1_f32, INK);
        style.spacing.interact_size.y = 34.;
        style.spacing.item_spacing = vec2(10., 6.);
        style.spacing.button_padding = vec2(12., 7.);
        style.visuals.widgets.inactive.corner_radius = 7.into();
        let bounds = ui.max_rect();
        ui.painter()
            .rect_filled(bounds, 0, Color32::from_rgb(245, 248, 253));
        Frame::new()
            .fill(WHITE)
            .inner_margin(Margin::symmetric(34, 15))
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.horizontal(|ui| {
                    mark(ui);
                    ui.label(text("OsWiz", 20., INK).strong());
                    ui.label(text(
                        if self.app_session {
                            "Windows apps"
                        } else {
                            "Setup"
                        },
                        20.,
                        SUB,
                    ));
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        if self.app_session {
                            if button(ui, "Minimize to ShellWiz", false) {
                                self.minimize(ui.ctx());
                            }
                            return;
                        }
                        let active = match self.step {
                            Step::Profile => 0,
                            Step::Review => 1,
                            Step::Run => 2,
                        };
                        for (n, s) in ["Preferences", "Review", "Progress"]
                            .iter()
                            .enumerate()
                            .rev()
                        {
                            let c = if n == active { BLUE } else { SUB };
                            ui.label(text(*s, 13., c).strong());
                            let (r, _) = ui.allocate_exact_size(vec2(23., 23.), Sense::hover());
                            ui.painter().circle_filled(
                                r.center(),
                                11.5,
                                if n == active { BLUE } else { LIGHT },
                            );
                            ui.painter().text(
                                r.center(),
                                Align2::CENTER_CENTER,
                                (n + 1).to_string(),
                                FontId::proportional(12.),
                                if n == active { WHITE } else { BLUE },
                            );
                            if n > 0 {
                                let (r, _) = ui.allocate_exact_size(vec2(22., 1.), Sense::hover());
                                ui.painter().rect_filled(r, 0, BORDER);
                            }
                        }
                    });
                });
            });
        let margin = ((ui.available_width() - 1050.) * 0.5).max(36.) as i32;
        let rect = ui
            .available_rect_before_wrap()
            .shrink2(vec2(margin as f32, 0.));
        ui.scope_builder(UiBuilder::new().max_rect(rect), |ui| {
            ScrollArea::vertical()
                .auto_shrink([false, false])
                .show(ui, |ui| {
                    ui.add_space(15.);
                    match self.step {
                        Step::Profile => self.profile(ui),
                        Step::Review => self.review(ui),
                        Step::Run if self.app_session => self.app_session_view(ui),
                        Step::Run => self.progress(ui),
                    }
                    ui.add_space(18.);
                });
        });
    }

    fn title(ui: &mut Ui, title: &str, subtitle: &str) {
        ui.label(text(title, 29., INK).strong());
        ui.label(text(subtitle, 15., SUB));
        ui.add_space(14.);
    }
    fn profile(&mut self, ui: &mut Ui) {
        Self::title(
            ui,
            "Make OsWiz yours",
            "Choose how to try Windows alongside ShellWiz. Your existing drives stay separate.",
        );
        card().show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.label(text("Windows setup", 17., INK).strong());
            ui.horizontal_wrapped(|ui| {
                ui.radio_value(&mut self.disk, false, text("Preview only", 15., INK));
                ui.add_space(16.);
                ui.add_enabled_ui(self.allow_disk, |ui| {
                    ui.radio_value(
                        &mut self.disk,
                        true,
                        text(if self.persistent {"Install on a new saved disk"} else {"Use a temporary virtual disk"}, 15., INK),
                    );
                });
            });
            ui.label(text(
                if self.linked.is_none() {
                    "No Windows VM is attached. Start with the OsWiz setup launcher or continue to ShellWiz."
                } else if !self.allow_disk {
                    "Read-only preview. No installation disk is attached."
                } else if self.disk && self.persistent {
                    "The new 64 GiB virtual disk and its firmware stay on this PC between sessions."
                } else if self.disk {
                    "The test disk and your settings are deleted when you leave this session."
                } else {
                    "No disk is attached. Choose a virtual disk to apply these settings."
                },
                14.,
                SUB,
            ));
            ui.add_space(9.);
            ui.separator();
            ui.add_space(8.);
            ui.add_enabled_ui(self.disk, |ui| {
                ui.columns(2, |cols| {
                    let left = &mut cols[0];
                    left.label(text("Registered owner", 13., SUB).strong());
                    left.add_space(3.);
                    left.add_sized(
                        [left.available_width(), 34.],
                        TextEdit::singleline(&mut self.name)
                            .hint_text("Your name")
                            .font(FontId::proportional(15.))
                            .char_limit(128)
                            .margin(Margin::symmetric(10, 8)),
                    );
                    field(&mut cols[1], "Regional format", &mut self.region, REGIONS);
                });
                ui.add_space(10.);
                ui.columns(2, |cols| {
                    field(&mut cols[0], "Keyboard", &mut self.keyboard, REGIONS);
                    field(&mut cols[1], "Time zone", &mut self.zone, ZONES);
                });
            });
        });
        ui.add_space(12.);
        Frame::new().fill(LIGHT).inner_margin(16).corner_radius(10).show(ui,|ui|{
            ui.set_width(ui.available_width());
            ui.label(text("Accounts stay private",14.,BLUE).strong());
            ui.label(text("Windows keeps its original display language. Sign-in, passwords and license prompts stay with each operating system.",14.,SUB));
        });
        ui.add_space(6.);
        let valid =
            !self.disk || !self.name.trim().is_empty() && !self.name.chars().any(char::is_control);
        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
            ui.add_enabled_ui(valid && self.linked.is_some(), |ui| {
                if button(ui, "Review setup", true) {
                    self.step = Step::Review;
                }
            });
            if button(ui, "Use ShellWiz", false) {
                ui.ctx().send_viewport_cmd(ViewportCommand::Close);
            }
            if !valid {
                ui.label(text("Enter an owner name to continue.", 14., SUB));
            }
        });
    }
    fn review(&mut self, ui: &mut Ui) {
        Self::title(
            ui,
            "Review your session",
            "This test boots virtual machines on this PC. It does not install over your current system.",
        );
        card().show(ui, |ui| {
            ui.set_width(ui.available_width());
            let mut item = |title: &str, summary: &str| {
                ui.horizontal(|ui| {
                    ui.add_sized([154., 36.], Label::new(text(title, 15., INK).strong()));
                    ui.label(text(summary, 14., SUB));
                });
            };
            item(
                "OsWiz",
                "KernelWiz, Linux and ShellWiz from the verified desktop image",
            );
            item(
                "Windows 11",
                if self.resume {
                    "Start from your saved disk. No setup answers will be attached."
                } else if self.persistent && self.disk {
                    "Install Tiny11 on a new 64 GiB virtual disk and keep it for later."
                } else if self.disk {
                    "Tiny11 with a blank 64 GiB sparse disk, deleted on exit"
                } else {
                    "Read-only DVD preview with no installation disk"
                },
            );
            if self.disk && !self.resume {
                item("Owner", self.name.trim());
                item("Region", REGIONS[self.region].0);
                item("Keyboard", REGIONS[self.keyboard].0);
                item("Time zone", ZONES[self.zone].0);
            }
            item(
                "macOS",
                if self.mac_feed {
                    "Waiting for an Apple silicon host to report restore progress."
                } else if self.mac.is_some() {
                    "Monitoring the Mac host log only"
                } else {
                    "Skipped. No Apple silicon host log is connected."
                },
            );
        });
        ui.add_space(14.);
        ui.label(text(if self.can_control{"Choose Windows controls when you need to review terms or sign in. Return here with F12."}else{"This preview is read-only. No answers are entered for you."},14.,SUB));
        ui.add_space(18.);
        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
            if button(
                ui,
                if self.resume {
                    "Resume Windows"
                } else if self.persistent && self.disk {
                    "Start installation"
                } else if self.disk {
                    "Start test"
                } else {
                    "Start preview"
                },
                true,
            ) {
                self.begin(ui.ctx());
            }
            if button(ui, if self.resume { "Use ShellWiz" } else { "Back" }, false) {
                if self.resume {
                    ui.ctx().send_viewport_cmd(ViewportCommand::Close);
                } else {
                    self.step = Step::Profile;
                }
            }
        });
    }

    pub(super) fn minimize(&mut self, ctx: &Context) {
        if self.controlling {
            self.send_console(b"Z");
            self.controlling = false;
        }
        eprintln!("KWL_WINDOWS_MINIMIZE");
        ctx.send_viewport_cmd(ViewportCommand::Minimized(true));
    }

    fn app_session_view(&mut self, ui: &mut Ui) {
        let live = self.runner.is_some() && self.texture.is_some();
        let linked = live && launcher::available();
        Self::title(
            ui,
            "Open Windows apps in ShellWiz",
            if linked {
                "Choose an app here or search in ShellWiz. Closing a temporary Notepad discards its text."
            } else {
                "Sign in through Windows controls. Run SHOWAPPS.CMD on the tools CD, choose L and press F12."
            },
        );
        card().show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal(|ui| {
                let width = ui.available_width() * 0.57;
                let (r, _) = ui.allocate_exact_size(vec2(width, width * 0.55), Sense::hover());
                let p = ui.painter();
                p.rect_filled(r, 8, DARK);
                if let Some(texture) = &self.texture {
                    let size = texture.size_vec2();
                    let scale = (r.width() / size.x).min(r.height() / size.y);
                    p.image(texture.id(), Rect::from_center_size(r.center(), size * scale),
                        Rect::from_min_max(Pos2::ZERO, pos2(1., 1.)), WHITE);
                } else {
                    p.text(r.center(), Align2::CENTER_CENTER,
                        if self.runner.is_some() { "Starting Windows…" } else { "Session closed" },
                        FontId::proportional(17.), WHITE);
                }
                ui.add_space(10.);
                ui.vertical(|ui| {
                    ui.label(text(if linked { "Windows apps connected" } else { "Windows 11" }, 18., INK).strong());
                    if linked {
                        ui.add_space(6.);
                        ui.horizontal_wrapped(|ui| {
                            for app in [launcher::App::Notepad, launcher::App::Characters] {
                                if button(ui, app.name(), true) {
                                    self.status = if app.open().is_ok() {
                                        format!("Requested {}.", app.name())
                                    } else {
                                        "Could not reach the Windows app service.".into()
                                    };
                                    self.record(&self.status.clone());
                                }
                            }
                        });
                    } else {
                        ui.label(text(&self.status, 14., SUB));
                    }
                    ui.add_space(6.);
                    if live && button(ui, "Windows controls", !linked) {
                        self.controlling = true;
                        self.send_console(b"C");
                    }
                    ui.add_space(8.);
                    if linked {
                        ui.label(text("Open up to four windows. Use the taskbar to return here or shut down Windows.", 14., SUB));
                        ui.label(text(&self.status, 13., SUB));
                    } else {
                        ui.label(text("Press F12 to return here. This window minimizes when your first app opens. Reopen it from the taskbar to shut down.", 14., SUB));
                    }
                });
            });
        });
        ui.add_space(8.);
        self.actions(ui, false, false);
    }

    fn progress(&mut self, ui: &mut Ui) {
        // The live deployment preview belongs to WinPE. Wait for the first
        // acknowledged frame from the booted disk before enabling input.
        let locked = self.runner.is_some() && self.persistent && self.disk && self.number < 4;
        Self::title(
            ui,
            if self.resume {
                "Resuming Windows"
            } else if self.disk && self.persistent {
                "Setting up Windows"
            } else if self.disk {
                "Testing your setup"
            } else {
                "Previewing OsWiz"
            },
            if locked && !self.resume {
                "Setup is automatic. Windows controls will appear when the new disk boots."
            } else {
                "Watch the virtual machines start. You can continue to ShellWiz when you finish."
            },
        );
        let live = self.runner.is_some() && self.texture.is_some();
        ui.columns(2, |cols| {
            for (i, col) in cols.iter_mut().enumerate() {
                let win = i == 0;
                Frame::new()
                    .fill(WHITE)
                    .stroke(Stroke::new(1_f32, BORDER))
                    .corner_radius(12)
                    .inner_margin(12)
                    .show(col, |ui| {
                        ui.set_width(ui.available_width());
                        ui.horizontal(|ui| {
                            ui.label(
                                text(if win { "Windows 11" } else { "macOS" }, 16., INK).strong(),
                            );
                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                let tag = if win && live {
                                    "Live"
                                } else if win && self.runner.is_none() {
                                    "Stopped"
                                } else if win {
                                    "Waiting"
                                } else if self.mac_texture.is_some() {
                                    "Restore video"
                                } else if self.mac.is_some() {
                                    "Host log"
                                } else if self.mac_feed {
                                    "Waiting"
                                } else {
                                    "Skipped"
                                };
                                ui.label(text(
                                    tag,
                                    13.,
                                    if win && live {
                                        Color32::from_rgb(0, 123, 88)
                                    } else {
                                        SUB
                                    },
                                ));
                            });
                        });
                        let w = ui.available_width();
                        let (r, _) = ui.allocate_exact_size(
                            vec2(w, (w * 0.56).min(if self.drawer { 170. } else { 246. })),
                            Sense::hover(),
                        );
                        let p = ui.painter();
                        p.rect_filled(r, 8, DARK);
                        if let Some(tex) = if win {
                            &self.texture
                        } else {
                            &self.mac_texture
                        } {
                            let sz = tex.size_vec2();
                            let sc = (r.width() / sz.x).min(r.height() / sz.y);
                            p.image(
                                tex.id(),
                                Rect::from_center_size(r.center(), sz * sc),
                                Rect::from_min_max(pos2(0., 0.), pos2(1., 1.)),
                                WHITE,
                            );
                        } else {
                            let (a, b) = if win && self.runner.is_none() {
                                ("Session closed", "Go back to review your settings".into())
                            } else if win {
                                (
                                    "Waiting for video",
                                    "Starting the local virtual machines".into(),
                                )
                            } else if let Some(mac) = &self.mac {
                                (
                                    mac.status,
                                    format!(
                                        "{:.0}% restored   /   Video on Mac",
                                        mac.fraction * 100.
                                    ),
                                )
                            } else {
                                if self.mac_feed {
                                    (
                                        "Waiting for restore",
                                        "No frames received from the Mac yet".into(),
                                    )
                                } else {
                                    ("No Mac connected", "Requires an Apple silicon host".into())
                                }
                            };
                            p.text(
                                r.center() - vec2(0., 13.),
                                Align2::CENTER_CENTER,
                                a,
                                FontId::proportional(17.),
                                WHITE,
                            );
                            p.text(
                                r.center() + vec2(0., 14.),
                                Align2::CENTER_CENTER,
                                b,
                                FontId::proportional(13.),
                                Color32::from_rgb(162, 185, 219),
                            );
                        }
                    });
            }
        });
        if let Some(mac) = &self.mac
            && mac.restoring
        {
            ui.label(text(
                format!("macOS restore   {:.0}%", mac.fraction * 100.),
                14.,
                SUB,
            ));
            ui.add(ProgressBar::new(mac.fraction).fill(BLUE).desired_height(5.));
        }
        ui.add_space(9.);
        let (heading, detail, fraction) = match self.install {
            Some((_, total)) if self.number == 4 => (
                "Windows installation",
                format!("{total} of {total} steps complete"),
                1.,
            ),
            Some((current, total)) => (
                "Windows installation",
                format!("Step {current} of {total}"),
                f32::from(current - 1) / f32::from(total),
            ),
            None => (
                "Boot progress",
                format!("{} of 4 checks", self.number),
                self.number as f32 / 4.,
            ),
        };
        ui.horizontal(|ui| {
            ui.label(text(heading, 15., INK).strong());
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                ui.label(text(detail, 14., SUB));
            });
        });
        ui.add(ProgressBar::new(fraction).fill(BLUE).desired_height(8.));
        ui.label(text(
            &self.status,
            14.,
            if self.error {
                Color32::from_rgb(171, 43, 33)
            } else {
                SUB
            },
        ));
        ui.add_space(8.);
        self.actions(ui, locked, live);
    }

    fn actions(&mut self, ui: &mut Ui, locked: bool, show_controls: bool) {
        ui.horizontal(|ui| {
            if button(
                ui,
                if self.drawer {
                    "Hide log  −"
                } else if self.app_session {
                    "Session log  +"
                } else {
                    "Setup log  +"
                },
                false,
            ) {
                self.drawer = !self.drawer;
            }
            if locked {
                ui.label(text("Read-only preview", 14., SUB));
                return;
            }
            if self.can_control && show_controls && button(ui, "Windows controls", true) {
                self.controlling = true;
                self.send_console(b"C");
            }
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                if let Some(r) = &mut self.runner {
                    if self.persistent && self.disk {
                        if button(ui, "Shut down VM", false)
                            && let Some(out) = &mut r.input
                        {
                            let _ = out.write_all(b"H");
                        }
                    } else if r.input.is_none() {
                        ui.label(text("Stopping the VM…", 14., SUB));
                    } else if button(
                        ui,
                        if self.stop_confirm {
                            "Discard test"
                        } else {
                            "Stop session"
                        },
                        false,
                    ) {
                        if self.disk && !self.stop_confirm {
                            self.stop_confirm = true;
                        } else {
                            if let Some(mut out) = r.input.take() {
                                let _ = out.write_all(b"X");
                            }
                            ui.ctx().send_viewport_cmd(ViewportCommand::Close);
                        }
                    }
                    if self.stop_confirm && r.input.is_some() && button(ui, "Keep running", false) {
                        self.stop_confirm = false;
                    }
                } else if button(ui, "Use ShellWiz", true) {
                    ui.ctx().send_viewport_cmd(ViewportCommand::Close);
                }
            });
        });
        if self.drawer {
            Frame::new()
                .fill(DARK)
                .corner_radius(9)
                .inner_margin(12)
                .show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    ScrollArea::vertical()
                        .id_salt("terminal")
                        .max_height(120.)
                        .stick_to_bottom(true)
                        .show(ui, |ui| {
                            for s in &self.log {
                                ui.label(
                                    text(s, 13., Color32::from_rgb(192, 225, 255)).monospace(),
                                );
                            }
                        });
                });
        }
    }
}
