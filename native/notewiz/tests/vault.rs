use notewiz::{MAX_BODY, MAX_NOTES, MAX_TITLE, Vault};

fn type_into(vault: &mut Vault, text: &str) {
    for byte in text.bytes() {
        vault.edit(byte);
    }
}

#[test]
fn welcome_has_live_links_and_backlinks() {
    let mut vault = Vault::new();
    assert_eq!(vault.active(), 0);
    assert_eq!(vault.title(0), "Welcome");
    assert!(vault.linked(0, 1));
    assert!(vault.linked(0, 2));
    assert!(vault.linked(1, 0));
    assert!(vault.linked(2, 0));
    assert!(!vault.linked(2, 1));
    let before = vault.len();
    assert!(vault.follow("project IDEAS"));
    assert_eq!(vault.active(), 1);
    assert!(vault.follow(" Welcome "));
    assert_eq!(vault.active(), 0);
    assert_eq!(vault.len(), before);
}

#[test]
fn markdown_survives_insertion_deletion_and_switching() {
    let mut vault = Vault::new();
    assert!(vault.create("New note"));
    let i = vault.active();
    type_into(&mut vault, "# Header\r- [ ] Task\n**bold**");
    assert_eq!(vault.body(i), "# Header\n- [ ] Task\n**bold**");
    vault.set_cursor(12);
    vault.edit(b'x');
    assert_eq!(vault.body(i), "# Header\n- [x ] Task\n**bold**");
    vault.edit(127);
    assert_eq!(vault.body(i), "# Header\n- [x] Task\n**bold**");
    vault.edit(8);
    vault.edit(b' ');
    vault.open(0);
    vault.open(i);
    assert_eq!(vault.body(i), "# Header\n- [ ] Task\n**bold**");
    assert_eq!(vault.cursor(), 13);
    vault.set_cursor(0);
    vault.edit(8);
    vault.edit(0x80);
    assert_eq!(vault.cursor(), 0);
    vault.edit(0x81);
    assert_eq!(vault.cursor(), 1);
    vault.set_cursor(usize::MAX);
    vault.edit(0x81);
    vault.edit(127);
    assert_eq!(vault.cursor(), vault.body(i).len());
}

#[test]
fn vertical_motion_keeps_column_through_short_and_empty_lines() {
    let mut vault = Vault::new();
    assert!(vault.create("Lines"));
    type_into(&mut vault, "alpha\nx\n\nomega\n");
    vault.set_cursor(4);
    for expected in [7, 8, 13, 15, 15] {
        vault.edit(0x83);
        assert_eq!(vault.cursor(), expected);
    }
    for expected in [13, 8, 7, 4, 4] {
        vault.edit(0x82);
        assert_eq!(vault.cursor(), expected);
    }
    vault.edit(0x83);
    vault.edit(0x80);
    vault.edit(0x82);
    assert_eq!(vault.cursor(), 0);
    vault.edit(0x82);
    vault.edit(0x83);
    vault.edit(8);
    assert_eq!(vault.body(vault.active()), "alphax\n\nomega\n");
}

#[test]
fn follow_creates_missing_notes_and_search_is_case_insensitive() {
    let mut vault = Vault::new();
    assert!(vault.create("A"));
    let from = vault.active();
    type_into(&mut vault, "Read [[Some story]] about a WINTER lake.");
    assert!(vault.follow("Some story"));
    let to = vault.active();
    assert_eq!(vault.title(to), "Some story");
    assert_eq!(vault.body(to), "");
    assert!(vault.linked(from, to));
    assert!(!vault.linked(to, from));
    assert!(vault.matches(from, "Winter Lake"));
    assert!(!vault.matches(to, "WINTER"));
    assert!(vault.matches(to, "sToRY"));
    assert!(vault.matches(from, ""));
    assert!(!vault.matches(usize::MAX, ""));
    assert!(!vault.matches(from, "café"));
    vault.open(from);
    vault.set_cursor(5);
    vault.edit(127);
    assert!(!vault.linked(from, to));
}

#[test]
fn rename_changes_exact_links_only_and_restores_each_cursor() {
    let mut vault = Vault::new();
    assert!(vault.create("One"));
    let target = vault.active();
    type_into(&mut vault, "[[ONE]] and [[ One  ]]");
    assert!(vault.create("Sender"));
    let source = vault.active();
    type_into(&mut vault, "[[one]] [[One day]] One [[ One ]] [[One");
    vault.set_cursor(5);
    vault.open(target);
    let at_end = vault.cursor();
    assert!(vault.rename("Note one"));
    assert_eq!(vault.body(target), "[[Note one]] and [[ Note one  ]]");
    assert_eq!(vault.cursor(), at_end + 10);
    assert!(vault.linked(target, target));
    assert!(vault.linked(source, target));
    vault.open(source);
    assert_eq!(
        vault.body(source),
        "[[Note one]] [[One day]] One [[ Note one ]] [[One"
    );
    assert_eq!(vault.cursor(), 10);
    vault.set_cursor(7);
    vault.open(target);
    assert!(vault.rename("A"));
    vault.open(source);
    assert_eq!(vault.cursor(), 3);
    assert_eq!(vault.body(source), "[[A]] [[One day]] One [[ A ]] [[One");
    assert!(vault.rename("SENDER"));
    assert_eq!(vault.title(source), "SENDER");
}

#[test]
fn rename_is_atomic_when_a_link_would_overflow() {
    let mut vault = Vault::new();
    assert!(vault.create("X"));
    let target = vault.active();
    type_into(&mut vault, "[[X]]");
    assert!(vault.create("Full"));
    let source = vault.active();
    type_into(&mut vault, "[[x]][[X]]");
    type_into(&mut vault, &".".repeat(MAX_BODY - 11));
    let original = vault.body(source).to_owned();
    vault.open(target);
    assert!(!vault.rename("XY"));
    assert_eq!(vault.title(target), "X");
    assert_eq!(vault.body(target), "[[X]]");
    assert_eq!(vault.body(source), original);
    vault.open(source);
    vault.edit(8);
    vault.open(target);
    assert!(vault.rename("XY"));
    vault.open(source);
    assert_eq!(vault.cursor(), MAX_BODY);
    assert_eq!(vault.body(source).len(), MAX_BODY);
    assert!(vault.body(source).starts_with("[[XY]][[XY]]"));
}

#[test]
fn note_and_title_limits_leave_the_vault_usable() {
    let mut vault = Vault::new();
    let before = vault.len();
    for invalid in [
        "",
        "  ",
        "[bracket]",
        "two\nlines",
        "\t",
        "café",
        &"x".repeat(MAX_TITLE + 1),
        "PROJECT IDEAS",
    ] {
        assert!(!vault.create(invalid));
        assert!(!vault.rename(invalid));
    }
    assert_eq!(vault.active(), 0);
    assert_eq!(vault.len(), before);
    vault.open(usize::MAX);
    assert_eq!(vault.title(usize::MAX), "");
    assert_eq!(vault.body(MAX_NOTES), "");
    assert!(!vault.linked(0, MAX_NOTES));
    assert!(!vault.linked(MAX_NOTES, 1));
    assert!(vault.create(&"x".repeat(MAX_TITLE)));
    while vault.len() < MAX_NOTES {
        assert!(vault.create(&format!("Note {}", vault.len())));
    }
    let last = vault.active();
    assert!(!vault.follow("Overflow"));
    assert_eq!(vault.active(), last);
    assert!(vault.follow("welcome"));
    assert_eq!(vault.active(), 0);
    assert_eq!(vault.len(), MAX_NOTES);
}

#[test]
fn full_body_rejects_insertions_but_permits_corrections() {
    let mut vault = Vault::new();
    assert!(vault.create("At capacity"));
    let slot = vault.active();
    type_into(&mut vault, &"a".repeat(MAX_BODY));
    vault.set_cursor(3);
    vault.edit(b'z');
    assert_eq!(vault.cursor(), 3);
    assert_eq!(vault.body(slot).len(), MAX_BODY);
    vault.edit(127);
    vault.edit(b'x');
    assert_eq!(vault.body(slot).len(), MAX_BODY);
    assert!(vault.body(slot).starts_with("aaaxa"));
    assert_eq!(vault.cursor(), 4);
    for key in [0, 9, 0x84, 0xfe, 0xff] {
        vault.edit(key);
    }
    assert_eq!(vault.cursor(), 4);
}
