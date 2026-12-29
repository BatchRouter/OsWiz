//! Input is only forwarded while the user is in the dedicated Windows view.
//! Use physical key positions so the keyboard layout stays Windows' decision.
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
    pub fn send_console(&mut self, data: &[u8]) {
        if let Some(stream) = self.runner.as_mut().and_then(|r| r.input.as_mut())
            && stream.write_all(data).is_err()
        {
            self.status = "The Windows control channel closed.".into();
            self.error = true;
            self.controlling = false;
        }
    }

    pub fn control_panel(&mut self, ui: &mut Ui) {
        let intel = self.intel_expanded;
        let Some(texture) = (if intel {
            self.mac_texture.as_ref()
        } else {
            self.texture.as_ref()
        }) else {
            self.controlling = false;
            self.intel_expanded = false;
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
                            RichText::new(if intel {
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
            if !intel {
                self.send_console(b"Z");
            }
            self.controlling = false;
            self.intel_expanded = false;
            return;
        }
        if intel || !ui.input(|i| i.focused) {
            return;
        }
        let response = ui.interact(image, ui.id().with("windows-console"), Sense::click());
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
            self.send_console(&data);
        }
        if let Some(pos) = response.interact_pointer_pos() {
            for (clicked, kind) in [
                (response.clicked(), b'L'),
                (response.secondary_clicked(), b'R'),
            ] {
                if clicked && let Some(data) = pointer(kind, image, pos) {
                    self.send_console(&data);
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
                self.send_console(&data);
            }
        }
        if ui.input(|input| input.focused) {
            for (key, mods) in keys {
                if let Some(packet) = key_packet(key, mods) {
                    if self.intel_preview && packet[1] == 76 && packet[2] & 6 == 6 {
                        continue;
                    }
                    self.send_console(&packet);
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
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
