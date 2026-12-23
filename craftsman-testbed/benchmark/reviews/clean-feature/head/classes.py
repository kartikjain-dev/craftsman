"""Gym classes and who is coming."""


class ClassError(Exception):
    pass


class GymClass:
    def __init__(self, name, capacity):
        if capacity < 1:
            raise ValueError("a class needs at least one place")
        self.name = name
        self.capacity = capacity
        self.booked = []
        self.waiting = []

    def places_left(self):
        return self.capacity - len(self.booked)

    def book(self, member):
        """Take a place, or join the waiting list when there is none."""
        if member in self.booked or member in self.waiting:
            raise ClassError("already on this class")
        if self.places_left():
            self.booked.append(member)
            return "booked"
        self.waiting.append(member)
        return "waiting"

    def cancel(self, member):
        """Drop a member and return whoever moved into their place."""
        if member in self.waiting:
            self.waiting.remove(member)
            return None
        if member not in self.booked:
            raise ClassError("not booked")
        self.booked.remove(member)
        if not self.waiting:
            return None
        promoted = self.waiting.pop(0)
        self.booked.append(promoted)
        return promoted
