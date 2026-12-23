"""The sheet the instructor prints."""


def roster(gym_class):
    lines = [f"{gym_class.name} ({len(gym_class.booked)}/{gym_class.capacity})"]
    lines.extend(f"- {member}" for member in gym_class.booked)
    return "\n".join(lines)


def timetable(classes):
    return "\n".join(
        f"{c.name}: {c.places_left()} left" for c in sorted(classes, key=lambda c: c.name)
    )
