def parse_line(line):
    """Parse one line produced by writer.to_line back into a list of strings."""
    return line.rstrip("\n").split(",")
