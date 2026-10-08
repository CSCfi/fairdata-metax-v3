"""Date parsing and issued/temporal-coverage extraction."""
from datetime import datetime


class DateMixin:
    def _fix_date_format(self, date: str) -> str:
        if not date:
            return ""
        try:
            if date.isdigit() and len(date) == 4:
                return f"{date}-01-01"

            return datetime.strptime(date, "%Y-%m-%d").date().isoformat()
        except ValueError:
            return ""

    def _convert_dates(self, dates: list, publication_year) -> tuple[str | None, list]:
        issued = None
        temporal = []
        seen_temporal = set()
        for d in dates:
            date_type = d.get("dateType")
            val = d.get("date", "")
            if date_type == "Issued":
                issued = self._fix_date_format(val)
            elif date_type in ("Collected", "Coverage"):
                if "/" in val:
                    start, end = val.split("/", 1)
                    entry = {"start_date": start, "end_date": end}
                else:
                    entry = {"start_date": val}
                key = tuple(entry.items())
                if key not in seen_temporal:
                    seen_temporal.add(key)
                    temporal.append(entry)
        if not issued and publication_year:
            issued = self._fix_date_format(str(publication_year))
        return issued, temporal
