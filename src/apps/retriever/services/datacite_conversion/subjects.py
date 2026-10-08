"""DataCite subject -> Metax keyword / field_of_science conversion."""
import re

from apps.refdata.models import FieldOfScience


class SubjectMixin:
    # okm-tieteenala concept scheme used by Metax's field_of_science refdata
    # (refdata_fieldsofscience). All FieldOfScience.url values live under
    # this prefix, e.g. http://www.yso.fi/onto/okm-tieteenala/ta113.
    FIELD_OF_SCIENCE_URL_PREFIX = "http://www.yso.fi/onto/okm-tieteenala/"

    # DataCite subjects with subjectScheme "Fields of Science and Technology
    # (FOS)" are free-text labels from the OECD/Frascati Manual (2007)
    # classification - DataCite does not supply a stable per-item identifier
    # for the specific FOS category (valueUri, when present, is usually just
    # the static URL of the OECD FOS PDF, identical for every subject entry).
    #
    # Metax's field_of_science reference data is imported from the
    # okm-tieteenala ontology (finto.fi), Finland's national implementation
    # of that same OECD FOS classification. Only okm-tieteenala's "broader"
    # tier is imported (7 top-level + 67 second-level concepts), and it
    # refines some OECD sub-fields into several narrower national ones (e.g.
    # OECD "Biological sciences" -> 4 separate okm-tieteenala concepts). So a
    # single DataCite FOS label can resolve to more than one Metax code.
    #
    # Keys are lowercased OECD FOS labels (major and minor); values are
    # okm-tieteenala notation codes (the path segment after .../okm-tieteenala/).
    FOS_LABEL_TO_OKM_TIETEENALA_CODES = {
        "natural sciences": ["ta1"],
        "mathematics": ["ta111", "ta112"],
        "computer and information sciences": ["ta113"],
        "physical sciences": ["ta114", "ta115"],
        "chemical sciences": ["ta116"],
        "earth and related environmental sciences": ["ta1171", "ta1172"],
        "biological sciences": ["ta1181", "ta1182", "ta1183", "ta1184"],
        "other natural sciences": ["ta119"],
        "engineering and technology": ["ta2"],
        "civil engineering": ["ta211", "ta212"],
        "electrical engineering, electronic engineering, information engineering": ["ta213"],
        "mechanical engineering": ["ta214"],
        "chemical engineering": ["ta215"],
        "materials engineering": ["ta216"],
        "medical engineering": ["ta217"],
        "environmental engineering": ["ta218"],
        "environmental biotechnology": ["ta219"],
        "industrial biotechnology": ["ta220"],
        "nano-technology": ["ta221"],
        "other engineering and technologies": ["ta222"],
        "medical and health sciences": ["ta3"],
        "basic medicine": ["ta3111", "ta3112"],
        "clinical medicine": [
            "ta3121", "ta3122", "ta3123", "ta3124", "ta3125", "ta3126", "ta313",
        ],
        "health sciences": ["ta3141", "ta3142", "ta315", "ta316", "ta317"],
        "health biotechnology": ["ta318"],
        "other medical sciences": ["ta319"],
        "agricultural sciences": ["ta4"],
        "agriculture, forestry, and fisheries": ["ta4111", "ta4112"],
        "animal and dairy science": ["ta412"],
        "veterinary science": ["ta413"],
        "agricultural biotechnology": ["ta414"],
        "other agricultural sciences": ["ta415"],
        "social sciences": ["ta5"],
        "psychology": ["ta515"],
        "economics and business": ["ta511", "ta512"],
        "educational sciences": ["ta516"],
        "sociology": ["ta5141", "ta5142"],
        "law": ["ta513"],
        "political science": ["ta517"],
        "social and economic geography": ["ta519"],
        "media and communications": ["ta518"],
        "other social sciences": ["ta520"],
        "humanities": ["ta6"],
        "history and archaeology": ["ta615"],
        "languages and literature": ["ta6121", "ta6122"],
        "philosophy, ethics and religion": ["ta611", "ta614"],
        "art (arts, history of arts, performing arts, music)": ["ta6131", "ta6132"],
        "other humanities": ["ta616"],
    }

    def _convert_subjects(self, subjects: list) -> tuple[list, list]:
        """Returns (keywords, field_of_science).

        DataCite Fields of Science subjects are matched against Metax's
        field_of_science reference data via FOS_LABEL_TO_OKM_TIETEENALA_CODES
        (see comment there for why a label crosswalk is needed instead of
        using DataCite's valueUri directly). Subjects already using a Metax
        okm-tieteenala URI are used as-is. FOS subjects that can't be resolved
        to reference data fall back to being kept as keywords, so they aren't
        silently dropped.
        """
        keywords = []
        fos_urls: dict[str, None] = {}  # dict used as an ordered set

        for s in subjects:
            subject = s.get("subject", "")
            if not subject:
                continue
            scheme = s.get("subjectScheme", "")
            value_uri = s.get("valueUri", "")
            scheme_uri = s.get("schemeUri", "")

            if value_uri.startswith(self.FIELD_OF_SCIENCE_URL_PREFIX):
                fos_urls[value_uri] = None
                continue

            is_fos = "Fields of Science" in scheme or scheme_uri.startswith(
                "http://www.oecd.org/science"
            )
            if is_fos:
                label = re.sub(r"^\s*FOS:\s*", "", subject, flags=re.IGNORECASE).strip().lower()
                codes = self.FOS_LABEL_TO_OKM_TIETEENALA_CODES.get(label)
                if codes:
                    for code in codes:
                        fos_urls[f"{self.FIELD_OF_SCIENCE_URL_PREFIX}{code}"] = None
                    continue

            keywords.append(subject)

        field_of_science = []
        if fos_urls:
            found = {fos.url: fos for fos in FieldOfScience.objects.filter(url__in=fos_urls)}
            field_of_science = [
                self._serialize_refdata(found[url]) for url in fos_urls if url in found
            ]

        return keywords, field_of_science
