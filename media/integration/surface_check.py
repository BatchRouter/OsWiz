"""Exercise fixed Win32 controls through virtual input on the diskless test CD."""
import time


def exercise(session, frames, evidence=None):
    def capture(name):
        if evidence is None:
            return
        from desktop.check_frame import check_frame
        time.sleep(5)
        ppm = session.serial.with_name(name + ".ppm")
        session.request("screendump", filename=str(ppm))
        with (evidence / (name + ".png")).open("xb") as target:
            target.write(check_frame(ppm.read_bytes()))

    def current(i):
        return frames(session.transcript())[i]

    def move(x, y):
        if not (0 <= x < 1152 and 0 <= y < 720):
            raise ValueError("Guest surface outside the test display")
        events = [{"type": "abs", "data": {"axis": axis, "value": round(v * 32767 / n)}}
                  for axis, v, n in (("x", x, 1151), ("y", y, 719))]
        session.request("input-send-event", events=events)
        time.sleep(1.7)

    def button(down):
        session.request("input-send-event", events=[{"type": "btn", "data": {"button": "left", "down": down}}])
        time.sleep(.5)

    def click(i, dx, dy):
        x, y, _ = current(i)
        move(x + dx, y + dy)
        button(True)
        button(False)
        time.sleep(1.5)

    def key(name):
        session.request("send-key", keys=[{"type": "qcode", "data": k} for k in name.split("-")],
                        **{"hold-time": 180})
        time.sleep(1)

    def changed(i, previous):
        session.wait(lambda s: frames(s)[i][2] != previous, 45)

    def unchanged(i, previous):
        if current(i)[2] != previous:
            raise RuntimeError(f"Unexpected change in window {i}")

    time.sleep(8)
    edit, listing = current(1)[2], current(2)[2]
    click(1, 56, 35)
    for letter in "wiz":
        key(letter)
        changed(1, edit)
        unchanged(2, listing)
        edit = current(1)[2]
    click(2, 70, 42)
    changed(2, listing)
    unchanged(1, edit)
    capture("typed")

    x, y, listing = current(2)
    move(x + 108, y - 12)
    button(True)
    try:
        for i in [1, 2, 3]:
            move(x + 108 + 10*i, y - 12 + 33*i)
    finally:
        button(False)
    session.wait(lambda s: frames(s)[2][:2] != (x, y), 30)
    unchanged(2, listing)
    capture("moved")

    click(1, 14, 44)
    key("alt-f4")
    text = session.wait(lambda s: "KWL_SURFACE_CLOSED id=1" in s, 40)
    if "KWL_SURFACE_CLOSED id=2" in text:
        raise RuntimeError("The second surface also closed")
    click(2, 70, 67)
    changed(2, listing)
    capture("remaining")
    key("alt-f4")
    session.wait(lambda s: "KWL_SURFACE_CLOSED id=2" in s, 40)
