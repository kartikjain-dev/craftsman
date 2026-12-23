"""Text views of the diary."""


def day_sheet(diary, room, day):
    lines = []
    for booking in diary.for_room(room):
        if booking.start.date() == day:
            times = f"{booking.start:%H:%M}-{booking.end:%H:%M}"
            lines.append(f"#{booking.booking_id} {times} {booking.owner}")
    return "\n".join(lines) or "free all day"
