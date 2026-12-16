# src/api/entities_api/platform_tools/definitions/perform_web_search.py
from copy import deepcopy

perform_web_search = {
    "type": "function",
    "function": {
        "name": "perform_web_search",
        "description": "Search the web for relevant pages. Returns titles, URLs and available snippets.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query.",
                },
            },
            "required": ["query"],
        },
    },
}

# Research uses the text-only discovery schema.
perform_web_search_text = deepcopy(perform_web_search)
perform_web_search["function"][
    "description"
] = "Search the web for relevant pages, images or videos. Defaults to text search."
perform_web_search["function"]["parameters"]["properties"]["content_types"] = {
    "type": "array",
    "items": {"type": "string", "enum": ["text", "image", "video"]},
    "minItems": 1,
    "maxItems": 3,
    "uniqueItems": True,
    "description": "Result categories. Defaults to text only.",
}
perform_web_search["function"]["parameters"]["properties"]["count"] = {
    "type": "integer",
    "minimum": 1,
    "maximum": 6,
    "description": "Maximum results per media category (default 3). Does not affect text search.",
}
