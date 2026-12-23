"""Text views of the diary."""


def day_sheet(diary, room, day):
    lines = []
    for booking in diary.for_room(room):
        if booking.start.date() == day:
            lines.append(f"{booking.start:%H:%M}-{booking.end:%H:%M} {booking.owner}")
    return "\n".join(lines) or "free all day"
