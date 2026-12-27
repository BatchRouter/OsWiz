use std::{env, path::PathBuf, process::Command};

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
        let mode = if env::var_os("CARGO_FEATURE_SVM_HANDOFF").is_some() {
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
