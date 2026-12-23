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

    def places_left(self):
        return self.capacity - len(self.booked)

    def book(self, member):
        if member in self.booked:
            raise ClassError("already booked")
        if not self.places_left():
            raise ClassError("class is full")
        self.booked.append(member)

    def cancel(self, member):
        if member not in self.booked:
            raise ClassError("not booked")
        self.booked.remove(member)
