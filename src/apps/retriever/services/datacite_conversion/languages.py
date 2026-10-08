"""DataCite language code -> Metax Language refdata resolution."""
from typing import Optional

from apps.refdata.models import Language


class LanguageMixin:
    # ISO 639-1 -> lexvo ISO 639-3 URL (used to look up Language refdata)
    LANGUAGE_CODE_TO_LEXVO = {
        "en": "http://lexvo.org/id/iso639-3/eng",
        "fi": "http://lexvo.org/id/iso639-3/fin",
        "sv": "http://lexvo.org/id/iso639-3/swe",
        "fr": "http://lexvo.org/id/iso639-3/fra",
        "de": "http://lexvo.org/id/iso639-3/deu",
        "es": "http://lexvo.org/id/iso639-3/spa",
        "it": "http://lexvo.org/id/iso639-3/ita",
        "nl": "http://lexvo.org/id/iso639-3/nld",
        "pt": "http://lexvo.org/id/iso639-3/por",
        "ru": "http://lexvo.org/id/iso639-3/rus",
        "zh": "http://lexvo.org/id/iso639-3/zho",
        "ja": "http://lexvo.org/id/iso639-3/jpn",
        "ar": "http://lexvo.org/id/iso639-3/ara",
    }

    def _convert_language(self, code: str) -> Optional[dict]:
        if not code:
            return None
        lexvo_url = self.LANGUAGE_CODE_TO_LEXVO.get(code)
        if lexvo_url:
            lang = Language.objects.filter(url=lexvo_url).first()
            if lang:
                return self._serialize_refdata(lang)
        lang = Language.objects.filter(url=f"http://lexvo.org/id/iso639-3/{code}").first()
        if lang:
            return self._serialize_refdata(lang)
        return None
