from environs import env

ZENODO_API_BASE = env.str("ROR_ZENODO_API_BASE", "https://zenodo.org/api")
ROR_DOWNLOAD_DIR = env.str("ROR_DOWNLOAD_DIR", ".")
ZENODO_CONCEPT_RECORD_ID = env.str("ROR_ZENODO_CONCEPT_RECORD_ID", "6347574")
ZENODO_ACCESS_TOKEN = env.str("ROR_ZENODO_ACCESS_TOKEN", "")
