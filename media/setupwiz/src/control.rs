//! Only the explicitly opened console receives input. The guest owns the layout.
use super::runner::Disc;
use super::{Key, Modifiers, Pos2, Rect, Setup, Ui};
use eframe::egui::{self, *};
use std::io::Write;

pub fn key_packet(key: Key, mods: Modifiers) -> Option<[u8; 3]> {
    use Key::*;
    let usage = match key {
        A | B | C | D | E | F | G | H | I | J | K | L | M | N | O | P | Q | R | S | T | U | V
        | W | X | Y | Z => 4 + key as u8 - A as u8,
        Num1 | Num2 | Num3 | Num4 | Num5 | Num6 | Num7 | Num8 | Num9 => 30 + key as u8 - Num1 as u8,
        Num0 => 39,
        Enter => 40,
        Escape => 41,
        Backspace => 42,
        Tab => 43,
        Space => 44,
        Minus => 45,
        Equals => 46,
        OpenBracket => 47,
        CloseBracket => 48,
        Backslash => 49,
        Semicolon => 51,
        Quote => 52,
        Backtick => 53,
        Comma => 54,
        Period => 55,
        Slash => 56,
        F1 | F2 | F3 | F4 | F5 | F6 | F7 | F8 | F9 | F10 | F11 => 58 + key as u8 - F1 as u8,
        Insert => 73,
        Home => 74,
        PageUp => 75,
        Delete => 76,
        End => 77,
        PageDown => 78,
        ArrowRight => 79,
        ArrowLeft => 80,
        ArrowDown => 81,
        ArrowUp => 82,
        _ => return None,
    };
    Some([
        b'K',
        usage,
        mods.shift as u8 | (mods.ctrl as u8) << 1 | (mods.alt as u8) << 2,
    ])
}

fn pointer(kind: u8, image: Rect, pos: Pos2) -> Option<[u8; 5]> {
    if !image.contains(pos) || !image.is_positive() {
        return None;
    }
    let v = (pos - image.min) / image.size();
    let x = ((v.x * 32767.).round() as u16).to_le_bytes();
    let y = ((v.y * 32767.).round() as u16).to_le_bytes();
    Some([kind, x[0], x[1], y[0], y[1]])
}

impl Setup {
    pub fn console_ready(&self, disc: Disc) -> bool {
        self.intel_controls
            && !self.controlling
            && !self.intel_expanded
            && self.runner.as_ref().is_some_and(|r| r.input.is_some())
            && self.stopped_disc != Some(disc)
            && (self.number >= 4 || self.stopped_disc.is_some())
            && match disc {
                Disc::Windows => self.texture.is_some(),
                Disc::Sierra => self.mac_texture.is_some(),
            }
    }

    pub fn open_console(&mut self, disc: Disc) {
        if !self.console_ready(disc) {
            return;
        }
        self.intel_expanded = disc == Disc::Sierra;
        self.controlling = disc == Disc::Windows;
        self.send_console(if self.intel_expanded { b"I" } else { b"C" });
    }

    pub fn leave_console(&mut self) {
        if self.controlling || (self.intel_expanded && self.intel_controls) {
            self.send_console(b"Z");
        }
        self.controlling = false;
        self.intel_expanded = false;
    }

    // Keep the frame's original target even if an earlier write lost the channel.
    fn send_input(&mut self, intel: bool, data: &[u8]) {
        if self.intel_preview && matches!(data, [b'K', 76, mods] if mods & 6 == 6) {
            return;
        }
        if intel {
            if self.intel_controls && self.intel_expanded && !self.controlling {
                let mut packet = [b'i'; 6];
                packet[1..=data.len()].copy_from_slice(data);
                self.send_console(&packet[..=data.len()]);
            }
        } else if self.controlling && !self.intel_expanded {
            self.send_console(data);
        }
    }

    pub fn send_console(&mut self, data: &[u8]) {
        if let Some(stream) = self.runner.as_mut().and_then(|r| r.input.as_mut())
            && stream.write_all(data).is_err()
        {
            if self.intel_controls {
                self.status = "The preview control channel closed.".into();
                self.intel_expanded = false;
                if let Some(runner) = self.runner.as_mut() {
                    runner.input = None;
                }
            } else {
                self.status = "The Windows control channel closed.".into();
            }
            self.error = true;
            self.controlling = false;
        }
    }

    pub fn control_panel(&mut self, ui: &mut Ui) {
        let intel = self.intel_expanded;
        if self.intel_controls
            && ui.input(|i| {
                !i.focused
                    || i.viewport().close_requested()
                    || i.events
                        .iter()
                        .any(|e| matches!(e, egui::Event::WindowFocused(false)))
            })
        {
            self.leave_console();
            return;
        }
        let Some(texture) = (if intel {
            self.mac_texture.as_ref()
        } else {
            self.texture.as_ref()
        }) else {
            if self.intel_controls {
                self.leave_console();
            } else {
                self.controlling = false;
                self.intel_expanded = false;
            }
            return;
        };
        let size = texture.size_vec2();
        let texture_id = texture.id();
        let all = ui.available_rect_before_wrap();
        let p = ui.painter();
        p.rect_filled(all, 0, Color32::from_rgb(15, 24, 40));
        let body = Rect::from_min_max(
            all.min + vec2(4., if self.app_session { 4. } else { 56. }),
            all.max - vec2(4., 4.),
        );
        let scale = (body.width() / size.x).min(body.height() / size.y);
        let image = Rect::from_center_size(body.center(), size * scale);
        p.image(
            texture_id,
            image,
            Rect::from_min_max(Pos2::ZERO, pos2(1., 1.)),
            Color32::WHITE,
        );
        let mut keys = Vec::new();
        // Drain navigation keys before egui can use them to activate a toolbar button.
        ui.input_mut(|input| {
            input.events.retain(|event| match event {
                egui::Event::Key {
                    key,
                    physical_key,
                    pressed,
                    modifiers,
                    ..
                } => {
                    if *pressed {
                        keys.push((physical_key.unwrap_or(*key), *modifiers));
                    }
                    false
                }
                _ => true,
            });
        });
        let mut back = keys.iter().any(|(key, _)| *key == Key::F12);
        if !self.app_session {
            Frame::new()
                .inner_margin(Margin::symmetric(16, 8))
                .show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    ui.horizontal(|ui| {
                        ui.label(
                            RichText::new(if intel { "Intel EFI" } else { "Windows 11" })
                                .size(17.)
                                .strong()
                                .color(Color32::WHITE),
                        );
                        ui.add_space(10.);
                        ui.label(
                            RichText::new(if self.intel_controls {
                                "Keys, clicks and scrolling go to this guest. F12 returns to setup."
                            } else if intel {
                                "View only"
                            } else {
                                "Keyboard and clicks go to this VM"
                            })
                            .size(14.)
                            .color(Color32::LIGHT_GRAY),
                        );
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            back |= ui
                                .add_sized([194., 36.], Button::new("Back to setup   F12"))
                                .clicked();
                            if !self.intel_preview
                                && ui
                                    .add_sized([145., 36.], Button::new("Ctrl + Alt + Del"))
                                    .clicked()
                            {
                                self.send_console(&[b'K', 76, 6]);
                            }
                        });
                    });
                });
        }
        if back {
            self.leave_console();
            return;
        }
        if (intel && !self.intel_controls) || !ui.input(|i| i.focused) {
            return;
        }
        let response = ui.interact(
            image,
            ui.id().with(if intel {
                "intel-console"
            } else {
                "windows-console"
            }),
            Sense::click(),
        );
        if self.intel_preview
            && response.hovered()
            && let Some(pos) = ui.input(|i| {
                i.events.iter().rev().find_map(|evt| match evt {
                    egui::Event::PointerMoved(pos) => Some(*pos),
                    _ => None,
                })
            })
            && let Some(data) = pointer(b'M', image, pos)
        {
            self.send_input(intel, &data);
        }
        if let Some(pos) = response.interact_pointer_pos() {
            for (clicked, kind) in [
                (response.clicked(), b'L'),
                (response.secondary_clicked(), b'R'),
            ] {
                if clicked && let Some(data) = pointer(kind, image, pos) {
                    self.send_input(intel, &data);
                }
            }
        }
        if response.hovered() {
            let (delta, pos) = ui.input(|i| {
                let dy = i
                    .events
                    .iter()
                    .filter_map(|event| match event {
                        egui::Event::MouseWheel { delta, .. } => Some(delta.y),
                        _ => None,
                    })
                    .sum::<f32>();
                (dy, i.pointer.hover_pos())
            });
            if delta != 0.
                && let Some(pos) = pos
                && let Some(data) = pointer(if delta > 0. { b'U' } else { b'D' }, image, pos)
            {
                self.send_input(intel, &data);
            }
        }
        if ui.input(|input| input.focused) {
            for (key, mods) in keys {
                if let Some(packet) = key_packet(key, mods) {
                    self.send_input(intel, &packet);
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::runner::{Event as WireEvent, Runner};
    use std::io::Read;
    use std::os::unix::net::UnixStream;
    use std::sync::mpsc::{Sender, channel};

    fn paired(ctx: &Context) -> (Setup, UnixStream, Sender<WireEvent>) {
        let (input, peer) = UnixStream::pair().unwrap();
        let (tx, rx) = channel();
        let mut setup = Setup {
            runner: Some(Runner {
                rx,
                input: Some(input),
            }),
            ..Setup::console_profile(178)
        };
        let pixels = ColorImage::filled([3, 2], Color32::BLUE);
        tx.send(WireEvent::Frame(pixels.clone())).unwrap();
        tx.send(WireEvent::AppleFrame(pixels)).unwrap();
        setup.pump(ctx);
        (setup, peer, tx)
    }

    fn check_wire(setup: Setup, mut peer: UnixStream, expected: &[u8]) {
        drop(setup); // Runner appends X on session teardown.
        let mut bytes = vec![];
        peer.read_to_end(&mut bytes).unwrap();
        assert_eq!(bytes, expected);
    }

    #[test]
    fn intel_input_requires_the_exact_paired_profile() {
        for flags in 0..=255 {
            let setup = Setup::console_profile(flags);
            assert_eq!(setup.intel_controls, flags == 178);
            assert_eq!(setup.intel_preview, matches!(flags, 130 | 146 | 178));
            assert_eq!(setup.can_control, flags & 16 != 0);
            assert_eq!(setup.mac_feed, flags & 32 != 0 && flags != 178);
        }
    }

    #[test]
    fn each_input_keeps_its_target_across_a_stop_and_late_frame() {
        let ctx = Context::default();
        let (mut setup, peer, tx) = paired(&ctx);
        setup.open_console(Disc::Sierra);
        assert!(!setup.intel_expanded);
        setup.number = 4;
        setup.open_console(Disc::Sierra);
        setup.open_console(Disc::Windows);
        setup.send_input(false, b"K\x04\x00");
        setup.send_input(true, b"K\x04\x00");
        setup.send_input(true, &[b'K', 76, 7]);
        let mut expected = b"IiK\x04\x00".to_vec();
        for &tag in b"MLRUD" {
            setup.send_input(true, &[tag, 1, 2, 3, 4]);
            expected.extend([b'i', tag, 1, 2, 3, 4]);
        }
        tx.send(WireEvent::PreviewStopped(Disc::Sierra)).unwrap();
        tx.send(WireEvent::AppleFrame(ColorImage::filled(
            [2, 2],
            Color32::BLUE,
        )))
        .unwrap();
        setup.pump(&ctx);
        assert!(!setup.intel_expanded && setup.mac_texture.is_none());
        setup.open_console(Disc::Sierra);
        setup.open_console(Disc::Windows);
        setup.send_input(true, b"K\x04\x00");
        setup.send_input(false, &[b'K', 76, 6]);
        setup.send_input(false, b"K\x05\x00");
        setup.leave_console();
        expected.extend_from_slice(b"ZCK\x05\x00ZX");
        check_wire(setup, peer, &expected);
    }

    #[test]
    fn blur_and_f12_release_without_forwarding_other_keys() {
        let ctx = Context::default();
        let (mut setup, peer, _tx) = paired(&ctx);
        setup.number = 4;
        for disc in [Disc::Windows, Disc::Sierra] {
            setup.open_console(disc);
            let key = |key| egui::Event::Key {
                key,
                physical_key: Some(key),
                pressed: true,
                repeat: false,
                modifiers: Modifiers::NONE,
            };
            let input = RawInput {
                focused: true,
                events: vec![
                    key(Key::A),
                    if disc == Disc::Windows {
                        egui::Event::WindowFocused(false)
                    } else {
                        key(Key::F12)
                    },
                ],
                ..Default::default()
            };
            let _ = ctx.run_ui(input, |ui| setup.draw(ui));
            assert!(!setup.controlling && !setup.intel_expanded);
        }
        check_wire(setup, peer, b"CZIZX");
    }

    #[test]
    fn image_bounds() {
        let r = Rect::from_min_size(pos2(11., 20.), vec2(800., 500.));
        assert!(pointer(b'L', r, pos2(10., 19.)).is_none());
        assert_eq!(pointer(b'L', r, r.min), Some([b'L', 0, 0, 0, 0]));
        assert_eq!(pointer(b'R', r, r.max), Some([b'R', 255, 127, 255, 127]));
    }
    #[test]
    fn physical_keys() {
        assert_eq!(key_packet(Key::F12, Modifiers::NONE), None);
        assert_eq!(key_packet(Key::Z, Modifiers::SHIFT), Some([b'K', 29, 1]));
        assert_eq!(key_packet(Key::Tab, Modifiers::NONE), Some([b'K', 43, 0]));
        assert_eq!(key_packet(Key::Num1, Modifiers::NONE), Some([b'K', 30, 0]));
        assert_eq!(key_packet(Key::F11, Modifiers::NONE), Some([b'K', 68, 0]));
    }
}
