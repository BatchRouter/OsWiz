mod runner;
mod view;
use eframe::egui::*;
use runner::{Event, Mac, Runner};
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
}

impl Setup {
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
        self.number = 0;
        self.step = Step::Run;
        self.stop_confirm = false;
        let profile = if self.disk {
            json!({"mode":"disposable","name":self.name.trim(),"locale":REGIONS[self.region].1,
                "keyboard":REGIONS[self.keyboard].1,"timezone":ZONES[self.zone].1})
        } else {
            json!({"mode":"preview"})
        };
        self.record(if self.disk {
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
        if self.auto {
            self.auto = false;
            self.begin(ctx);
        }
        if self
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
                Event::Frame(frame) => {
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
                Event::Stage(step, message) => {
                    if step < 0 {
                        self.error = true;
                    } else {
                        self.number = step;
                    }
                    self.record(&message);
                    self.status = message;
                }
                Event::End(success) => {
                    self.runner = None;
                    self.texture = None;
                    if !self.error {
                        self.error = !success;
                        self.status = if success {
                            "VM stopped. Temporary session closed."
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
        self.draw(ui);
    }
}

fn main() -> eframe::Result {
    let (linked, flags) = match runner::connect() {
        Some((stream, flags)) => (Some(stream), flags),
        None => (None, 0),
    };
    eprintln!("KWL_SETUP_START flags={flags}");
    let options = eframe::NativeOptions {
        viewport: ViewportBuilder::default()
            .with_inner_size([1024., 630.])
            .with_min_inner_size([830., 560.])
            .with_fullscreen(true)
            .with_title("OsWiz Setup"),
        ..Default::default()
    };
    eframe::run_native(
        "OsWiz Setup",
        options,
        Box::new(|cc| {
            wiz_ui::configure_product_local(&cc.egui_ctx, wiz_ui::Product::ShellWiz);
            cc.egui_ctx.set_theme(Theme::Light);
            cc.egui_ctx.set_visuals(Visuals::light());
            Ok(Box::new(Setup {
                linked,
                allow_disk: flags & 1 != 0,
                auto: flags & 2 != 0,
                ..Default::default()
            }))
        }),
    )
}
