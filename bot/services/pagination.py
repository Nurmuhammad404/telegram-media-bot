from dataclasses import dataclass

PAGE_SIZE = 8


@dataclass(frozen=True)
class Page[T]:
    items: list[T]
    number: int
    total_items: int
    size: int = PAGE_SIZE

    @property
    def total_pages(self) -> int:
        return max(1, -(-self.total_items // self.size))
