"""Default-language inference plus title/description conversion."""


class TitleMixin:
    def _infer_default_language(self, attrs: dict) -> str:
        lang = attrs.get("language")
        if lang:
            return lang
        titles = attrs.get("titles", [])
        if titles and titles[0].get("lang"):
            return titles[0]["lang"][:2]
        return "en"

    def _convert_title(self, titles: list, default_lang: str = "en") -> dict:
        result = {}
        for t in titles:
            if "titleType" not in t:
                result[t.get("lang", default_lang)[:2]] = t["title"]
        if not result and titles:
            t = titles[0]
            result[t.get("lang", default_lang)[:2]] = t["title"]
        return result

    def _convert_description(self, descriptions: list, default_lang: str = "en") -> dict:
        abstracts = [d for d in descriptions if d.get("descriptionType") == "Abstract"]
        chosen = abstracts or descriptions[:1]
        return {d.get("lang", default_lang)[:2]: d["description"] for d in chosen}
