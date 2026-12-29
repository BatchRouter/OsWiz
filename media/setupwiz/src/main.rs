mod control;
mod launcher;
mod runner;
mod view;
use eframe::egui::*;
use runner::{Disc, Event, Mac, Runner};
use serde_json::json;
use std::time::{Duration, Instant};

const REGIONS: &[(&str, &str)] = &[
    ("English (United States)", "en-US"),
    ("English (United Kingdom)", "en-GB"),
    ("Svenska (Sverige)", "sv-SE"),
    ("Norsk bokmål", "nb-NO"),
    ("Dansk", "da-DK"),
    ("Suomi", "fi-FI"),
    ("Deutsch", "de-DE"),
    ("Français", "fr-FR"),
];
const ZONES: &[(&str, &str)] = &[
    ("UTC", "UTC"),
    ("Stockholm, Berlin, Oslo", "W. Europe Standard Time"),
    ("London, Dublin", "GMT Standard Time"),
    ("Paris, Copenhagen", "Romance Standard Time"),
    ("Helsinki", "FLE Standard Time"),
    ("New York", "Eastern Standard Time"),
    ("Los Angeles", "Pacific Standard Time"),
];
#[derive(Default, PartialEq)]
enum Step {
    #[default]
    Profile,
    Review,
    Run,
}

#[derive(Default)]
struct Setup {
    app_session: bool,
    preview: bool,
    local_preview: bool,
    shutting_down: bool,
    app_wait: bool,
    on_demand: bool,
    preparing: bool,
    wake: Option<launcher::Wake>,
    queued: Option<launcher::App>,
    step: Step,
    name: String,
    region: usize,
    keyboard: usize,
    zone: usize,
    disk: bool,
    runner: Option<Runner>,
    texture: Option<TextureHandle>,
    status: String,
    error: bool,
    number: i64,
    install: Option<(u8, u8)>,
    log: Vec<String>,
    start: Option<Instant>,
    drawer: bool,
    mac: Option<Mac>,
    last_poll: Option<Instant>,
    last_frame: Option<Instant>,
    stop_confirm: bool,
    auto: bool,
    linked: Option<std::os::unix::net::UnixStream>,
    allow_disk: bool,
    persistent: bool,
    resume: bool,
    can_control: bool,
    controlling: bool,
    check_profile: bool,
    mac_feed: bool,
    intel_preview: bool,
    intel_controls: bool,
    intel_expanded: bool,
    stopped_disc: Option<Disc>,
    mac_texture: Option<TextureHandle>,
}

impl Setup {
    fn console_profile(flags: u8) -> Self {
        Self {
            intel_preview: matches!(flags, 130 | 146 | 178),
            intel_controls: flags == 178,
            can_control: flags & 16 != 0,
            mac_feed: flags != 178 && flags & 32 != 0,
            ..Default::default()
        }
    }

    fn record(&mut self, line: &str) {
        let t = self.start.map_or(0, |time| time.elapsed().as_secs());
        self.log
            .push(format!("{:02}:{:02}   {}", t / 60, t % 60, line));
        if self.log.len() > 160 {
            self.log.remove(0);
        }
    }

    fn begin(&mut self, ctx: &Context) {
        self.start = Some(Instant::now());
        self.log.clear();
        self.texture = None;
        self.last_frame = None;
        self.status = "Connecting to the local setup service".into();
        self.error = false;
        self.stopped_disc = None;
        self.shutting_down = false;
        self.app_wait = false;
        self.number = 0;
        self.install = None;
        self.step = Step::Run;
        self.stop_confirm = false;
        let profile = if self.on_demand {
            eprintln!("KWL_WINDOWS_REQUEST");
            json!({"mode":"preview-apps"})
        } else if self.resume {
            json!({"mode":"resume"})
        } else if self.disk {
            json!({"mode":if self.persistent {"persistent"} else {"disposable"},"name":self.name.trim(),"locale":REGIONS[self.region].1,
                "keyboard":REGIONS[self.keyboard].1,"timezone":ZONES[self.zone].1})
        } else {
            json!({"mode":"preview"})
        };
        self.record(if self.preview {
            "Starting an offline, temporary Windows preview"
        } else if self.resume {
            "Reopening the saved Windows VM"
        } else if self.disk && self.persistent {
            "New saved Windows VM requested"
        } else if self.disk {
            "Disposable Windows session requested"
        } else {
            "Read-only boot requested"
        });
        let Some(stream) = self.linked.take() else {
            return;
        };
        match runner::launch(ctx.clone(), &profile, stream) {
            Ok(r) => self.runner = Some(r),
            Err(_) => {
                self.error = true;
                self.status = "The VM connection closed. Restart the setup VM.".into();
                self.record("Local setup service could not start");
            }
        }
    }

    fn pump(&mut self, ctx: &Context) {
        if let Some(app) = self.wake.as_ref().and_then(launcher::Wake::pending) {
            self.queued = Some(app);
            if self.linked.is_some() {
                self.begin(ctx);
            }
        }
        if self.auto {
            self.auto = false;
            self.begin(ctx);
        }
        if !self.app_session
            && !self.mac_feed
            && !self.intel_preview
            && self
                .last_poll
                .is_none_or(|t| t.elapsed() >= Duration::from_secs(2))
        {
            let mac = runner::mac_status();
            if self.mac.as_ref().map(|m| m.status) != mac.as_ref().map(|m| m.status)
                && let Some(m) = &mac
            {
                self.record(m.status);
            }
            self.mac = mac;
            self.last_poll = Some(Instant::now());
        }
        while let Some(event) = self.runner.as_ref().and_then(|r| r.rx.try_recv().ok()) {
            match event {
                Event::AppWait(waiting, message) => {
                    if self.app_session && !self.shutting_down {
                        self.app_wait = waiting;
                        self.record(&message);
                        self.status = message;
                        if waiting {
                            ctx.send_viewport_cmd(ViewportCommand::Minimized(false));
                        }
                    }
                }
                Event::AppsReady => {
                    if self.app_session && !self.shutting_down {
                        self.status = "Your Windows apps are open in ShellWiz.".into();
                        self.record("Received the first Windows app window");
                        self.minimize(ctx);
                    }
                }
                Event::Apple(meta) => {
                    if self.intel_preview {
                        continue;
                    }
                    if !meta.restoring {
                        self.mac_texture = None;
                    }
                    if self.mac.as_ref().map(|m| m.status) != Some(meta.status) {
                        self.record(meta.status);
                    }
                    self.mac = Some(meta);
                }
                Event::AppleFrame(frame) => {
                    if self.intel_controls && self.stopped_disc == Some(Disc::Sierra) {
                        continue;
                    }
                    if self.intel_preview || self.mac.as_ref().is_some_and(|m| m.restoring) {
                        if self.intel_preview && self.mac_texture.is_none() {
                            eprintln!("KWL_SETUP_INTEL_VIDEO");
                            self.record("Intel EFI display connected");
                        }
                        match &mut self.mac_texture {
                            Some(texture) => texture.set(frame, TextureOptions::LINEAR),
                            None => {
                                self.mac_texture = Some(ctx.load_texture(
                                    "mac-restore",
                                    frame,
                                    TextureOptions::LINEAR,
                                ))
                            }
                        }
                    }
                }
                Event::CheckTab => {
                    if self.check_profile && self.texture.is_some() {
                        self.send_console(b"C");
                        self.send_console(&control::key_packet(Key::Tab, Modifiers::NONE).unwrap());
                        self.send_console(b"Z");
                        self.record("Tested keyboard focus with Tab");
                    }
                }
                Event::Frame(frame) => {
                    if self.intel_controls && self.stopped_disc == Some(Disc::Windows) {
                        continue;
                    }
                    if self.last_frame.is_none() {
                        eprintln!("KWL_SETUP_VIDEO");
                    }
                    self.last_frame = Some(Instant::now());
                    match &mut self.texture {
                        Some(texture) => texture.set(frame, TextureOptions::LINEAR),
                        None => {
                            self.texture =
                                Some(ctx.load_texture("windows", frame, TextureOptions::LINEAR))
                        }
                    }
                }
                Event::PreviewStopped(disc) => {
                    if !self.intel_preview {
                        continue;
                    }
                    if self.intel_controls {
                        self.leave_console();
                    }
                    self.stopped_disc = Some(disc);
                    self.error = true;
                    let message = match disc {
                        Disc::Windows => {
                            self.controlling = false;
                            self.texture = None;
                            "Windows stopped. You can keep watching the Intel EFI disc."
                        }
                        Disc::Sierra => {
                            self.intel_expanded = false;
                            self.mac_texture = None;
                            "The Intel EFI preview stopped. You can keep watching Windows Setup."
                        }
                    };
                    self.status = message.into();
                    self.record(message);
                    eprintln!("KWL_SETUP_ONE_STOPPED");
                }
                Event::Stage(step, message, install) => {
                    if step < 0 {
                        if self.intel_controls {
                            self.leave_console();
                        }
                        self.error = true;
                    } else {
                        self.number = step;
                        if let Some(checkpoint) = install {
                            self.install = Some(checkpoint);
                        } else if (self.on_demand || self.local_preview) && step >= 3 {
                            self.preparing = false;
                            self.install = None;
                        }
                    }
                    self.record(&message);
                    self.status = message;
                }
                Event::End(success) => {
                    if self.intel_controls {
                        self.leave_console();
                    }
                    self.controlling = false;
                    self.intel_expanded = false;
                    self.shutting_down = false;
                    self.app_wait = false;
                    self.wake = None;
                    if self.intel_preview {
                        self.mac_texture = None;
                    }
                    self.runner = None;
                    self.texture = None;
                    if !self.error {
                        self.error = !success;
                        self.status = if success {
                            "Windows shut down. You can return to ShellWiz."
                        } else {
                            "The Windows session has ended."
                        }
                        .into();
                        self.record(&self.status.clone());
                    }
                }
            }
        }
        ctx.request_repaint_after(Duration::from_secs(1));
    }
}

impl eframe::App for Setup {
    fn ui(&mut self, ui: &mut Ui, _frame: &mut eframe::Frame) {
        self.pump(ui.ctx());
        if self.app_session && self.runner.is_some() && ui.input(|i| i.viewport().close_requested())
        {
            ui.ctx().send_viewport_cmd(ViewportCommand::CancelClose);
            self.minimize(ui.ctx());
        }
        self.draw(ui);
    }
}

fn main() -> eframe::Result {
    if let Some(code) = launcher::shortcut() {
        std::process::exit(code);
    }
    let (linked, flags) = match runner::connect() {
        Some((stream, flags)) => (Some(stream), flags),
        None => (None, 0),
    };
    eprintln!("KWL_SETUP_START flags={flags}");
    if matches!(flags, 146 | 178) {
        eprintln!("KWL_PAIRED_CONTROLS_READY");
    }
    if flags == 178 {
        eprintln!("KWL_INTEL_CONTROLS_READY");
    }
    let on_demand = matches!(flags, 156 | 157);
    let preview = on_demand || flags == 159;
    let app_session =
        (flags == 31 || preview) && std::path::Path::new("/run/wiz/surfaces.apps").is_file();
    if preview && !app_session {
        eprintln!("Preview requires the OsWiz application bridge");
        return Ok(());
    }
    let fresh = flags == 159 && std::path::Path::new("/run/wiz/fresh-windows.apps").is_file();
    let viewport = if app_session {
        eprintln!("KWL_WINDOWS_SESSION");
        wiz_ui::frameless(
            ViewportBuilder::default()
                .with_title("Windows apps")
                .with_inner_size([760., if fresh { 556. } else { 438. }])
                .with_min_inner_size([640., 400.])
                .with_position([196., 100.]),
        )
    } else {
        ViewportBuilder::default()
            .with_inner_size([1152., 720.])
            .with_min_inner_size([830., 560.])
            .with_decorations(false)
            .with_position([0., 0.])
            .with_fullscreen(true)
            .with_title("OsWiz Setup")
    };
    let options = eframe::NativeOptions {
        viewport,
        ..Default::default()
    };
    eframe::run_native(
        "OsWiz Setup",
        options,
        Box::new(|cc| {
            wiz_ui::configure_product_local(&cc.egui_ctx, wiz_ui::Product::ShellWiz);
            if !app_session {
                cc.egui_ctx.set_theme(Theme::Light);
                cc.egui_ctx.set_visuals(Visuals::light());
            }
            let wake = if on_demand {
                let socket = launcher::Wake::listen()?;
                eprintln!("KWL_WINDOWS_IDLE");
                Some(socket)
            } else {
                None
            };
            Ok(Box::new(Setup {
                app_session,
                preview,
                local_preview: preview
                    && std::path::Path::new("/run/wiz/local-windows.apps").is_file(),
                on_demand,
                preparing: flags == 156 || fresh,
                wake,
                linked,
                disk: flags & (8 | 64) != 0,
                name: if flags & 64 != 0 {
                    "OsWiz Lab".into()
                } else {
                    String::new()
                },
                keyboard: if flags & 64 != 0 { 2 } else { 0 },
                region: if flags & 64 != 0 { 2 } else { 0 },
                zone: if flags & 64 != 0 { 1 } else { 0 },
                persistent: flags & 4 != 0,
                resume: flags & 8 != 0,
                check_profile: flags & 64 != 0,
                step: if flags & 8 != 0 {
                    Step::Review
                } else {
                    Step::Profile
                },
                allow_disk: flags & 1 != 0,
                auto: flags & 2 != 0,
                ..Setup::console_profile(flags)
            }))
        }),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ending_the_stream_preserves_a_windows_startup_failure() {
        let (tx, rx) = std::sync::mpsc::channel();
        let mut setup = Setup {
            app_session: true,
            runner: Some(Runner { rx, input: None }),
            ..Default::default()
        };
        let message = "The Windows preview stopped unexpectedly.";
        tx.send(Event::Stage(-1, message.into(), None)).unwrap();
        tx.send(Event::End(true)).unwrap();
        setup.pump(&Context::default());
        assert!(setup.error && setup.runner.is_none());
        assert_eq!(setup.status, message);
    }

    #[test]
    fn app_delay_clears_on_recovery_or_shutdown() {
        let ctx = Context::default();
        let (tx, rx) = std::sync::mpsc::channel();
        let mut setup = Setup {
            app_session: true,
            runner: Some(Runner { rx, input: None }),
            ..Default::default()
        };
        for waiting in [true, false, true] {
            tx.send(Event::AppWait(waiting, "Response status".into()))
                .unwrap();
            setup.pump(&ctx);
            assert_eq!(setup.app_wait, waiting);
            assert!(setup.runner.is_some());
        }
        tx.send(Event::End(true)).unwrap();
        setup.pump(&ctx);
        assert!(!setup.app_wait);
    }

    #[test]
    fn a_ram_install_switches_to_first_boot_without_losing_the_app_request() {
        let ctx = Context::default();
        let (tx, rx) = std::sync::mpsc::channel();
        let mut setup = Setup {
            local_preview: true,
            app_session: true,
            preparing: true,
            queued: Some(launcher::App::Notepad),
            runner: Some(Runner { rx, input: None }),
            ..Default::default()
        };
        tx.send(Event::Stage(3, "Applying Tiny11".into(), Some((3, 8))))
            .unwrap();
        setup.pump(&ctx);
        assert!(setup.preparing && setup.install == Some((3, 8)));
        tx.send(Event::Stage(3, "First boot".into(), None)).unwrap();
        setup.pump(&ctx);
        assert!(!setup.preparing && setup.install.is_none());
        assert!(setup.queued == Some(launcher::App::Notepad));
    }

    #[test]
    fn a_stopped_preview_removes_only_its_own_frame() {
        for disc in [Disc::Windows, Disc::Sierra] {
            let ctx = Context::default();
            let (tx, rx) = std::sync::mpsc::channel();
            let mut setup = Setup {
                intel_preview: true,
                controlling: disc == Disc::Windows,
                intel_expanded: disc == Disc::Sierra,
                runner: Some(Runner { rx, input: None }),
                ..Default::default()
            };
            let pixels = ColorImage::filled([3, 2], Color32::BLUE);
            tx.send(Event::Frame(pixels.clone())).unwrap();
            tx.send(Event::AppleFrame(pixels.clone())).unwrap();
            tx.send(Event::PreviewStopped(disc)).unwrap();
            setup.pump(&ctx);
            assert!(setup.error && setup.runner.is_some());
            assert!(!setup.controlling && !setup.intel_expanded);
            assert_eq!(setup.texture.is_none(), disc == Disc::Windows);
            assert_eq!(setup.mac_texture.is_none(), disc == Disc::Sierra);
            tx.send(if disc == Disc::Sierra {
                Event::Frame(pixels)
            } else {
                Event::AppleFrame(pixels)
            })
            .unwrap();
            setup.pump(&ctx);
            assert!(setup.runner.is_some());
            assert_eq!(setup.texture.is_some(), disc == Disc::Sierra);
            assert_eq!(setup.mac_texture.is_some(), disc == Disc::Windows);
            tx.send(Event::End(true)).unwrap();
            setup.pump(&ctx);
            assert!(
                setup.runner.is_none() && setup.texture.is_none() && setup.mac_texture.is_none()
            );
        }
    }
}
