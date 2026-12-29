//! Aggregate Linux counters for the interval between two preview samples.
//! These cover the whole desktop, including both guests and optical verification.
use serde_json::Value;
use std::fs::File;
use std::io::Read;
use std::time::{Duration, Instant};

#[derive(Default)]
pub(super) struct Sample {
    available_mib: Option<u64>,
    refault_file: Option<u64>,
    memory_some_us: Option<u64>,
    reads: Option<u64>,
    sectors: Option<u64>,
    read_ms: Option<u64>,
}

fn bounded(reader: impl Read, limit: u64) -> Option<String> {
    let mut text = String::new();
    reader.take(limit + 1).read_to_string(&mut text).ok()?;
    (text.len() as u64 <= limit).then_some(text)
}

fn source(path: &str, limit: u64) -> String {
    File::open(path)
        .ok()
        .and_then(|f| bounded(f, limit))
        .unwrap_or_default()
}

fn fields<'a>(text: &'a str, label: &str) -> Option<std::str::SplitAsciiWhitespace<'a>> {
    text.lines().find_map(|line| {
        let mut words = line.split_ascii_whitespace();
        (words.next()? == label).then_some(words)
    })
}

fn number(word: &str) -> Option<u64> {
    if !word.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    word.parse().ok()
}

fn display(value: Option<u64>) -> String {
    value.map_or_else(|| "na".to_owned(), |v| v.to_string())
}

fn delta(current: Option<u64>, previous: Option<u64>) -> String {
    display(current.zip(previous).and_then(|(a, b)| a.checked_sub(b)))
}

// Count each read once at the optical frontend. The blockdev nodes have
// empty device names and their parent/file entries can repeat the same I/O.
fn optical(stats: &Value, node: &str) -> Option<[u64; 4]> {
    let mut matches = stats
        .as_array()?
        .iter()
        .filter(|row| row["node-name"] == node);
    let row = &matches.next()?["stats"];
    if matches.next().is_some() {
        return None;
    }
    Some([
        row["rd_operations"].as_u64()?,
        row["rd_bytes"].as_u64()?,
        row["rd_total_time_ns"].as_u64()?,
        row["failed_rd_operations"].as_u64()?,
    ])
}

fn cpu_times(cpus: &Value, mut read: impl FnMut(u32) -> String) -> Option<[u64; 2]> {
    let cpus = cpus.as_array()?;
    if cpus.len() != 2 {
        return None;
    }
    let mut seen = Vec::new();
    let mut totals = [0u64; 2];
    for cpu in cpus {
        let id = u32::try_from(cpu["thread-id"].as_u64()?).ok()?;
        if id == 0 {
            return None;
        }
        if seen.contains(&id) {
            continue;
        }
        seen.push(id);
        let data = read(id);
        let mut fields = data.split_ascii_whitespace();
        for value in &mut totals {
            *value = value.checked_add(number(fields.next()?)?)?;
        }
    }
    Some(totals)
}

pub(super) struct Monitor {
    start: Instant,
    previous: Sample,
    next: Duration,
    last_poll: Instant,
    max_gap: Duration,
    backlog: u32,
}

impl Monitor {
    pub(super) fn start(start: Instant) -> Self {
        Self {
            start,
            previous: Sample::read(),
            next: Duration::from_secs(5),
            last_poll: start,
            max_gap: Duration::ZERO,
            backlog: 0,
        }
    }

    pub(super) fn poll(&mut self, vm: &mut super::Machine, full: bool) -> std::io::Result<()> {
        let now = Instant::now();
        let age = now.duration_since(self.start);
        self.max_gap = self.max_gap.max(now.duration_since(self.last_poll));
        self.last_poll = now;
        self.backlog = self.backlog.saturating_add(u32::from(full));
        // Bound serial volume and keep the preview responsive after boot.
        if age < self.next || age.as_secs() > 600 {
            return Ok(());
        }
        self.next = age + Duration::from_secs(if age.as_secs() < 120 { 5 } else { 30 });
        let (pid, stats, cpus) = vm.sierra_stats()?;
        let sample = Sample::read();
        let age_ms = age.as_millis();
        println!(
            "{} age_ms={age_ms} max_poll_gap_ms={} full_reads={}",
            sample.report(&self.previous),
            self.max_gap.as_millis(),
            self.backlog
        );
        self.previous = sample;
        self.max_gap = Duration::ZERO;
        self.backlog = 0;
        // Print cumulative counters. No device-provided names, thread IDs
        // or raw serial data cross into the desktop log.
        for node in ["loop1", "loop2"] {
            if let Some([ops, bytes, ns, errors]) = optical(&stats, node) {
                println!(
                    "OW_LINUX_SIERRA_IO age_ms={age_ms} node={node} ops={ops} bytes={bytes} ns={ns} errors={errors}"
                );
            } else {
                println!("OW_LINUX_SIERRA_IO age_ms={age_ms} node={node} unavailable");
            }
        }
        if let Some([run, wait]) = cpu_times(&cpus, |tid| {
            source(&format!("/proc/{pid}/task/{tid}/schedstat"), 512)
        }) {
            println!("OW_LINUX_SIERRA_CPU age_ms={age_ms} run_ns={run} wait_ns={wait}");
        } else {
            println!("OW_LINUX_SIERRA_CPU age_ms={age_ms} unavailable");
        }
        Ok(())
    }
}

impl Sample {
    pub(super) fn read() -> Self {
        Self::parse(
            &source("/proc/meminfo", 16 * 1024),
            &source("/proc/vmstat", 64 * 1024),
            &source("/proc/pressure/memory", 1024),
            &source("/sys/block/sr0/stat", 1024),
        )
    }

    fn parse(meminfo: &str, vmstat: &str, pressure: &str, optical: &str) -> Self {
        let available_mib = fields(meminfo, "MemAvailable:").and_then(|mut words| {
            let kib = number(words.next()?)?;
            (words.next()? == "kB").then_some(kib / 1024)
        });
        let refault_file =
            fields(vmstat, "workingset_refault_file").and_then(|mut words| number(words.next()?));
        let memory_some_us = fields(pressure, "some")
            .and_then(|mut words| words.find_map(|word| word.strip_prefix("total=")))
            .and_then(number);
        let mut stats = optical
            .lines()
            .next()
            .unwrap_or_default()
            .split_ascii_whitespace();
        let reads = stats.next().and_then(number);
        // The second field counts merged reads, not completed sectors.
        let sectors = stats.nth(1).and_then(number);
        let read_ms = stats.next().and_then(number);
        Self {
            available_mib,
            refault_file,
            memory_some_us,
            reads,
            sectors,
            read_ms,
        }
    }

    pub(super) fn report(&self, previous: &Self) -> String {
        format!(
            "OW_LINUX_PRESSURE available_mib={} refault_file_delta={} memory_some_us_delta={} reads_delta={} sectors_delta={} read_ms_delta={}",
            display(self.available_mib),
            delta(self.refault_file, previous.refault_file),
            delta(self.memory_some_us, previous.memory_some_us),
            delta(self.reads, previous.reads),
            delta(self.sectors, previous.sectors),
            delta(self.read_ms, previous.read_ms),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn count_only_the_selected_optical_frontend() {
        let disk = json!({"node-name":"loop2","device":"","stats":{"rd_operations":9,"rd_bytes":1024,
            "rd_total_time_ns":5400,"failed_rd_operations":0},"parent":{"stats":{"rd_bytes":1024}}});
        assert_eq!(optical(&json!([disk]), "loop2"), Some([9, 1024, 5400, 0]));
        assert_eq!(optical(&json!([disk]), "loop1"), None);
        assert_eq!(optical(&json!([disk, disk]), "loop2"), None);
        assert_eq!(optical(&json!([{"node-name":"loop2"}]), "loop2"), None);
    }

    #[test]
    fn never_double_count_a_shared_vcpu_thread() {
        let cpus = |n| json!([{"thread-id":5},{"thread-id":n}]);
        let stats = |_| "32 9 2".to_owned();
        assert_eq!(cpu_times(&cpus(5), stats), Some([32, 9]));
        assert_eq!(cpu_times(&cpus(6), stats), Some([64, 18]));
        assert_eq!(cpu_times(&cpus(0), stats), None);
        assert_eq!(cpu_times(&cpus(6), |_| String::new()), None);
    }

    #[test]
    fn current_memory_and_interval_counters_keep_their_units() {
        let before = Sample::parse(
            "MemAvailable: 8192 kB",
            "workingset_refault_file 12",
            "some avg10=0.01 total=300",
            "  15 9 200 70 0 0 0 0 0 0 0",
        );
        let after = Sample::parse(
            "MemFree: 3 kB\nMemAvailable:  4097 kB\n",
            "workingset_refault_anon 90\nworkingset_refault_file 15\n",
            "full avg10=0.02 total=900\nsome avg10=0.00 total=300\n",
            "  16 71 208 74 9 7 11 0 0 0 0\n",
        );
        assert_eq!(
            after.report(&before),
            "OW_LINUX_PRESSURE available_mib=4 refault_file_delta=3 memory_some_us_delta=0 reads_delta=1 sectors_delta=8 read_ms_delta=4"
        );
    }

    #[test]
    fn unavailable_or_reset_counters_never_imply_zero() {
        let missing = "OW_LINUX_PRESSURE available_mib=na refault_file_delta=na memory_some_us_delta=na reads_delta=na sectors_delta=na read_ms_delta=na";
        let sample = Sample::parse("", "workingset_refault_file 5", "some total=7", "4 0 8 9");
        let reset = Sample::parse("", "workingset_refault_file 0", "some total=1", "3 0 2 0");
        assert_eq!(reset.report(&sample), missing);
        assert_eq!(sample.report(&Sample::default()), missing);
        assert_eq!(Sample::default().report(&sample), missing);
        let invalid = Sample::parse(
            "MemAvailable: 2048 bytes",
            "workingset_refault_file 18446744073709551616",
            "full total=9\nsome total=private",
            "private 0 -4",
        );
        assert_eq!(invalid.report(&sample), missing);
    }

    #[test]
    fn bounds_reject_truncated_or_non_utf8_sources() {
        assert_eq!(bounded(&b"abc"[..], 3).as_deref(), Some("abc"));
        assert!(bounded(&b"abcd"[..], 3).is_none());
        assert!(bounded(&[0xff][..], 3).is_none());
    }
}
