use std::{env, path::PathBuf, process::Command};

#[cfg(feature = "svm-board")]
mod acpi;

#[cfg(feature = "svm-board")]
fn emit_acpi(dir: &std::path::Path) {
    // OVMF installs its own copies and fixes up the live pointers.
    let mut page = [0; 4096];
    let end = acpi::build(&mut page, 0).unwrap();
    let offsets = [acpi::FACS, acpi::DSDT, acpi::FADT, acpi::MADT];
    #[cfg(feature = "svm-hpet")]
    let (end, offsets) = {
        let at = end.next_multiple_of(8);
        let hpet = acpi::hpet();
        page[at..at + hpet.len()].copy_from_slice(&hpet);
        let [facs, dsdt, fadt, madt] = offsets;
        (at + hpet.len(), [facs, dsdt, fadt, madt, at])
    };
    for i in offsets {
        let n = u32::from_le_bytes(page[i + 4..i + 8].try_into().unwrap()) as usize;
        assert!(n >= 36 && i + n <= end);
    }
    let bytes = page[..end]
        .iter()
        .map(u8::to_string)
        .collect::<Vec<_>>()
        .join(",");
    let positions = offsets
        .iter()
        .map(usize::to_string)
        .collect::<Vec<_>>()
        .join(",");
    std::fs::write(dir.join("tables.h"), format!(
        "static const uint8_t acpi_data[] = {{{bytes}}};\nstatic const size_t acpi_offsets[] = {{{positions}}};\n"
    )).unwrap();
}

fn main() {
    println!("cargo:rerun-if-changed=kernelwiz");
    if env::var("TARGET").unwrap() != "x86_64-unknown-none" {
        return;
    }
    println!("cargo:rerun-if-env-changed=OSWIZ_DESKTOP");
    if let Some(path) = env::var_os("OSWIZ_DESKTOP") {
        println!("cargo:rerun-if-changed={}", PathBuf::from(path).display());
    }
    let base = PathBuf::from(env::var_os("CARGO_MANIFEST_DIR").unwrap()).join("kernelwiz");
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    println!(
        "cargo:rustc-link-arg-bin=kernelwiz=-T{}",
        base.join("kernel.ld").display()
    );
    if env::var_os("CARGO_FEATURE_DESKTOP").is_some() {
        println!("cargo:rerun-if-env-changed=OSWIZ_APPS");
        if let Some(dir) = env::var_os("OSWIZ_APPS") {
            println!("cargo:rerun-if-changed={}", PathBuf::from(dir).display());
        }
    }
    if env::var_os("CARGO_FEATURE_SVM_READER").is_some() {
        println!("cargo:rerun-if-changed=experiments/efi-reader");
        #[cfg(feature = "svm-board")]
        emit_acpi(&out);
        let mode = if cfg!(feature = "svm-board") {
            "board"
        } else if env::var_os("CARGO_FEATURE_SVM_HANDOFF").is_some() {
            "start"
        } else {
            "load"
        };
        assert!(
            Command::new("bash")
                .arg("experiments/efi-reader/volume.sh")
                .arg(out.join("reader.img"))
                .arg(mode)
                .status()
                .unwrap()
                .success()
        );
    }
    for name in [
        "bridge",
        "isolation",
        "exception",
        "spin",
        "linux",
        "darwin",
        "protect",
        "winentry",
    ] {
        let obj = out.join(format!("{name}.o"));
        let src = base.join("probes").join(format!("{name}.S"));
        assert!(
            Command::new("as")
                .arg("--64")
                .arg(src)
                .arg("-o")
                .arg(&obj)
                .status()
                .unwrap()
                .success()
        );
        let target = out.join(name);
        let mut linker = Command::new("ld");
        linker
            .args(["-m", "elf_x86_64", "-T"])
            .arg(base.join("probes/user.ld"));
        if name != "linux" {
            linker.arg("--oformat=binary");
        }
        linker.arg(&obj);
        if name == "winentry" {
            let win = out.join("win64.o");
            assert!(
                Command::new("as")
                    .arg("--64")
                    .arg(base.join("probes/win64.S"))
                    .arg("-o")
                    .arg(&win)
                    .status()
                    .unwrap()
                    .success()
            );
            linker.arg(win);
        }
        assert!(linker.arg("-o").arg(&target).status().unwrap().success());
    }
}
