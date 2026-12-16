# src/api/entities_api/platform_tools/definitions/search_web_page.py
search_web_page = {
    "type": "function",
    "function": {
        "name": "search_web_page",
        "description": "Find a keyword or phrase across a previously retrieved web page. Returns matching excerpts.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Previously retrieved URL.",
                },
                "query": {
                    "type": "string",
                    "description": "Keyword or phrase to find.",
                },
            },
            "required": ["url", "query"],
        },
    },
}
