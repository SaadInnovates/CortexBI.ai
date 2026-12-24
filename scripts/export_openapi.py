"""Write the API's OpenAPI spec to apps/web/src/lib/api/openapi.json (input for the typed web client)."""

import json
import sys
from pathlib import Path

from cortexbi_api.main import create_app
from cortexbi_api.settings import Settings

out = Path(sys.argv[1] if len(sys.argv) > 1 else "apps/web/src/lib/api/openapi.json")
spec = create_app(Settings(llm_provider="none")).openapi()
out.write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"wrote {out}")
