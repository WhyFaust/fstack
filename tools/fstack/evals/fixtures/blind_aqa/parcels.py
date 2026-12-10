class Manifest:
    def __init__(self) -> None:
        self.entries: list[str] = []

    def scan(self, parcel: str) -> int:
        label = parcel.strip().upper()
        if not label:
            raise ValueError("empty parcel")
        if label in self.entries:
            raise ValueError("already scanned")
        self.entries.append(label)
        return len(self.entries)
