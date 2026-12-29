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

// Use the panel height before entering the scroll area. Leave room for
// the heading, status, optional progress bar and two recent log entries.
fn startup_height(height: f32, progress: bool) -> f32 {
    let reserved = if progress { 156. } else { 124. };
    (height - reserved).clamp(90., 720.)
}
fn card() -> Frame {
    Frame::new()
        .fill(WHITE)
        .stroke(Stroke::new(1_f32, BORDER))
        .corner_radius(14)
        .inner_margin(20)
}
fn button(ui: &mut Ui, label: &str, primary: bool) -> bool {
    action_button(ui, label, primary).clicked()
}
fn action_button(ui: &mut Ui, label: &str, primary: bool) -> Response {
    let b = Button::new(text(label, 14., if primary { WHITE } else { INK }).strong())
        .fill(if primary { BLUE } else { WHITE })
        .corner_radius(8)
        .stroke(Stroke::new(1_f32, if primary { BLUE } else { BORDER }));
    ui.add_sized([145., 40.], b)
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
        if self.app_session {
            self.app_session_view(ui);
            return;
        }
        if self.controlling || self.intel_expanded {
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
                    ui.label(text("Setup", 20., SUB));
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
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
                if self.intel_preview {
                    "Intel EFI"
                } else {
                    "macOS"
                },
                if self.intel_preview {
                    "Read-only EFI boot test with no installation disk"
                } else if self.mac_feed {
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

    fn request_app(&mut self, app: launcher::App) {
        self.status = if app.open().is_ok() {
            format!("Opening {}…", app.name())
        } else {
            "The Windows app service disconnected. Try again when it reconnects.".into()
        };
        self.record(&self.status.clone());
    }

    fn app_session_view(&mut self, ui: &mut Ui) {
        use wiz_ui::{Button as Action, Header, Icon, Product, Row};
        let p = wiz_ui::palette(ui.ctx());
        let running = self.runner.is_some();
        let idle = self.on_demand && self.linked.is_some();
        let live = running && self.texture.is_some();
        let provider = (running && !idle && !self.shutting_down)
            .then(launcher::provider)
            .flatten();
        let linked = provider.is_some();
        let startup =
            self.local_preview && running && !linked && !self.shutting_down && self.number < 4;
        let installing = self.local_preview && !self.on_demand && self.preparing;
        let about = provider == Some(launcher::Provider::Wzl3);
        if linked {
            self.wake = None;
            if self.preview {
                self.texture = None;
            }
        }
        if linked
            && !self.app_wait
            && let Some(app) = self.queued.take()
        {
            self.request_app(app);
        }
        if !running || self.shutting_down {
            self.queued = None;
        }
        let mut back = false;
        Header::new(Product::ShellWiz)
            .title("Windows apps")
            .window()
            .show_inside(ui, |bar| {
                bar.trailing(|ui| {
                    if self.controlling {
                        back = ui
                            .add(Action::secondary(Icon::Back, "Back to apps   F12"))
                            .clicked();
                        if ui
                            .add(Action::quiet(Icon::Keyboard, "Ctrl + Alt + Del"))
                            .clicked()
                        {
                            self.send_console(&[b'K', 76, 6]);
                        }
                    } else {
                        if ui
                            .add(Action::tab(self.drawer, Icon::List, "Session log"))
                            .clicked()
                        {
                            self.drawer = !self.drawer;
                            if startup {
                                if self.drawer {
                                    self.send_console(b"V");
                                } else {
                                    self.send_console(b"v");
                                    self.texture = None;
                                }
                            }
                        }
                        if !self.preview
                            && ui
                                .add_enabled(live, Action::quiet(Icon::Display, "Windows controls"))
                                .clicked()
                        {
                            self.controlling = true;
                            self.send_console(b"C");
                        }
                    }
                });
            });
        if back {
            self.send_console(b"Z");
            self.controlling = false;
        }
        if self.controlling {
            self.control_panel(ui);
            return;
        }
        let footer = Frame::new()
            .fill(p.bg)
            .inner_margin(Margin::symmetric(20, 12));
        Panel::bottom("session-footer")
            .frame(footer)
            .show_inside(ui, |ui| {
                ui.horizontal(|ui| {
                    ui.label(text(
                        if self.preview {
                            "Offline preview  ·  Changes are discarded at shutdown"
                        } else {
                            "Windows 11  ·  Saved VM"
                        },
                        13.,
                        p.muted,
                    ));
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        if idle {
                            if ui
                                .add(Action::secondary(Icon::Back, "Use ShellWiz"))
                                .clicked()
                            {
                                self.minimize(ui.ctx());
                            }
                        } else if running && self.on_demand && (self.preparing || self.number < 3) {
                            ui.label(text("Keep OsWiz open", 13., p.muted));
                        } else if self.shutting_down {
                            if ui
                                .add(Action::secondary(Icon::Close, "Discard Windows session"))
                                .clicked()
                            {
                                self.send_console(b"X");
                            }
                        } else if running {
                            if ui
                                .add(Action::secondary(
                                    Icon::Power,
                                    if installing {
                                        "Cancel installation"
                                    } else {
                                        "Shut down Windows"
                                    },
                                ))
                                .clicked()
                            {
                                self.queued = None;
                                self.shutting_down = self.local_preview;
                                self.send_console(b"H");
                                self.record(if installing {
                                    "Cancelled temporary installation"
                                } else {
                                    "Requested Windows shutdown"
                                });
                            }
                        } else if ui.add(Action::secondary(Icon::Close, "Close")).clicked() {
                            ui.ctx().send_viewport_cmd(ViewportCommand::Close);
                        }
                    });
                });
            });
        CentralPanel::default().frame(Frame::new().fill(p.panel).inner_margin(22)).show_inside(ui, |ui| {
            let preview_height = startup_height(ui.available_height(), self.preparing && self.install.is_some());
            ScrollArea::vertical().auto_shrink([false,false]).show(ui, |ui| {
                let (heading, detail) = if idle && self.preparing {
                    ("Set up Windows on first use", "Opening an app creates a separate 64 GiB sparse lab disk. This can take several minutes.")
                } else if idle {
                    ("Windows is off", "Open an app here or in ShellWiz search to start the offline preview.")
                } else if !running {
                    ("Session ended", self.status.as_str())
                } else if self.shutting_down {
                    ("Shutting down Windows", "If Windows stops responding, discard the temporary session to stay in ShellWiz.")
                } else if self.app_wait {
                    ("Waiting for a Windows app", self.status.as_str())
                } else if about {
                    ("Connected to Windows", "Open an app here. ShellWiz search also offers Notepad and Character Map.")
                } else if linked {
                    ("Connected to Windows", "Open an app here or find it in ShellWiz search.")
                } else if installing {
                    ("Installing Tiny11 in memory", self.status.as_str())
                } else if self.on_demand && self.preparing {
                    ("Preparing Windows", self.status.as_str())
                } else if startup && self.drawer {
                    ("Windows startup", "Read only. Close Session log to return to the app list.")
                } else if startup {
                    ("Starting Windows in Linux", "Choose an app now. Open Session log to watch startup.")
                } else if self.preview {
                    ("Starting Windows", "Choose an app to open automatically when Windows is ready.")
                } else {
                    ("Connect Windows", "Sign in using Windows controls. Run SHOWAPPS.CMD on the tools CD, choose L and press F12.")
                };
                ui.label(text(heading, 21., p.text).strong());
                ui.label(text(detail, 14., p.muted));
                if running && self.preparing && let Some((step, total)) = self.install {
                    ui.add_space(5.);
                    ui.add(ProgressBar::new(f32::from(step-1)/f32::from(total))
                        .fill(p.accent).text(format!("Step {step} of {total}")).desired_height(19.));
                }
                if startup && self.drawer {
                    ui.add_space(8.);
                    let (r, _) = ui.allocate_exact_size(vec2(ui.available_width(), preview_height), Sense::hover());
                    let painter = ui.painter();
                    painter.rect_filled(r, 8, DARK);
                    if let Some(tex) = &self.texture {
                        let size = tex.size_vec2();
                        let scale = (r.width() / size.x).min(r.height() / size.y);
                        painter.image(tex.id(), Rect::from_center_size(r.center(), size * scale),
                            Rect::from_min_max(pos2(0., 0.), pos2(1., 1.)), WHITE);
                    } else {
                        painter.text(r.center(), Align2::CENTER_CENTER, "Waiting for a startup frame",
                            FontId::proportional(14.), WHITE);
                    }
                    ui.add_space(8.);
                    for entry in self.log.iter().rev() {
                        ui.label(text(entry, 13., p.muted).monospace());
                    }
                    return;
                }
                ui.add_space(12.);
                Frame::new().fill(p.bg).corner_radius(9).stroke(Stroke::new(1_f32, p.line)).inner_margin(8).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    for (app, icon, desc) in [
                        (launcher::App::Notepad, Icon::Document, "Temporary text document"),
                        (launcher::App::Characters, Icon::Text, "Browse characters by font"),
                        (launcher::App::About, Icon::Info, "Windows version and build · View only"),
                    ] {
                        if app == launcher::App::About && !about {
                            continue;
                        }
                        let pending = self.queued == Some(app);
                        let enabled = !self.shutting_down && !self.app_wait && (idle || linked || (running && self.preview));
                        let label = if pending { "Cancel" } else if idle && self.preparing { "Set up and open" } else if idle || linked { "Open" } else { "Open when ready" };
                        let action = if pending { Icon::Close } else { Icon::Open };
                        let row = Row::new(app.name()).line(desc).icon(icon).chosen(pending);
                        let clicked = ui.push_id(app.name(), |ui| {
                            row.show_with(ui, |ui| ui.add_enabled(enabled, Action::secondary(action, label)).clicked()).inner
                        }).inner;
                        if clicked {
                            if idle {
                                self.queued = Some(app);
                                self.begin(ui.ctx());
                            } else if linked {
                                self.request_app(app);
                            } else {
                                self.queued = (!pending).then_some(app);
                            }
                        }
                    }
                });
                ui.add_space(6.);
                if let Some(app) = self.queued {
                    let suffix = if self.preparing { " Cancel only clears the app request." } else { "" };
                    ui.label(text(format!("{} will open when Windows is ready.{suffix}", app.name()), 13., p.accent));
                } else if running && !self.preparing {
                    ui.label(text(&self.status, 13., p.muted));
                }
                if self.drawer {
                    ui.add_space(6.);
                    for entry in self.log.iter().rev() {
                        ui.label(text(entry, 13., p.muted).monospace());
                    }
                }
            });
        });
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
            if self.intel_preview {
                if self.intel_controls {
                    "Choose a guest to control. Both discs are read-only. Press F12 to return to this screen."
                } else if self.can_control {
                    "Try Windows Setup or enlarge the Intel EFI display. Both discs are read-only. F12 brings you back."
                } else {
                    "Both discs are read-only. Watch each screen to check whether the installer starts."
                }
            } else if locked && !self.resume {
                "Setup is automatic. Windows controls will appear when the new disk boots."
            } else {
                "Watch the virtual machines start. You can continue to ShellWiz when you finish."
            },
        );
        let live = self.runner.is_some() && self.texture.is_some();
        ui.columns(2, |cols| {
            for (i, col) in cols.iter_mut().enumerate() {
                let win = i == 0;
                let stopped = self.intel_preview
                    && self.stopped_disc
                        == Some(if win {
                            crate::runner::Disc::Windows
                        } else {
                            crate::runner::Disc::Sierra
                        });
                Frame::new()
                    .fill(WHITE)
                    .stroke(Stroke::new(1_f32, BORDER))
                    .corner_radius(12)
                    .inner_margin(12)
                    .show(col, |ui| {
                        ui.set_width(ui.available_width());
                        ui.horizontal(|ui| {
                            let title = if win {
                                "Windows 11"
                            } else if self.intel_preview {
                                "Intel EFI"
                            } else {
                                "macOS"
                            };
                            ui.label(text(title, 16., INK).strong());
                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                let active = if win {
                                    live
                                } else {
                                    self.intel_preview
                                        && self.runner.is_some()
                                        && self.mac_texture.is_some()
                                };
                                let tag = if stopped {
                                    "Stopped"
                                } else if active && self.intel_preview {
                                    "Video connected"
                                } else if active {
                                    "Live"
                                } else if (win || self.intel_preview) && self.runner.is_none() {
                                    "Stopped"
                                } else if win || self.intel_preview {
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
                                    if active {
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
                            let (a, b) = if (win || self.intel_preview) && self.runner.is_none() {
                                ("Session closed", "Go back to review your settings".into())
                            } else if stopped {
                                (
                                    "Preview stopped",
                                    "The virtual machine is no longer running".into(),
                                )
                            } else if win {
                                (
                                    "Waiting for video",
                                    "Starting the local virtual machines".into(),
                                )
                            } else if self.intel_preview {
                                ("Waiting for video", "Starting the Intel EFI disc".into())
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
                if self.intel_preview {
                    "Preview connections"
                } else {
                    "Boot progress"
                },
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
            let connected = self.runner.as_ref().is_some_and(|r| r.input.is_some());
            if self.intel_controls {
                for (disc, label) in [
                    (Disc::Windows, "Windows controls"),
                    (Disc::Sierra, "Intel EFI controls"),
                ] {
                    if self.console_ready(disc)
                        && ui
                            .push_id(label, |ui| {
                                action_button(ui, label, disc == Disc::Windows)
                                    .clicked_by(PointerButton::Primary)
                            })
                            .inner
                        && ui.input(|i| i.focused)
                    {
                        self.open_console(disc);
                    }
                }
            } else if self.can_control
                && show_controls
                && connected
                && (!self.intel_preview || self.number >= 4 || self.stopped_disc.is_some())
                && button(ui, "Windows controls", true)
            {
                self.controlling = true;
                self.send_console(b"C");
            }
            if self.intel_preview
                && !self.intel_controls
                && connected
                && self.mac_texture.is_some()
                && button(ui, "View Intel EFI", false)
            {
                self.intel_expanded = true;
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn startup_reserves_space_for_recent_messages() {
        for height in [248., 286., 404., 880.] {
            for progress in [false, true] {
                let preview = startup_height(height, progress);
                assert!(preview + if progress { 156. } else { 124. } <= height);
            }
        }
        assert!(startup_height(404., true) > 170.);
        assert!(startup_height(880., true) > startup_height(404., true));
    }
}
