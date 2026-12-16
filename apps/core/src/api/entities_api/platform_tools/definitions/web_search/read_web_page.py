# src/api/entities_api/platform_tools/definitions/read_web_page.py
read_web_page = {
    "type": "function",
    "function": {
        "name": "read_web_page",
        "description": "Retrieve a web page as Markdown. Returns page 0 of the cached 4,000-character chunks.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Absolute HTTP or HTTPS URL.",
                },
                "force_refresh": {
                    "type": "boolean",
                    "description": "Bypass the cache and retrieve fresh content.",
                    "default": False,
                },
            },
            "required": ["url"],
        },
    },
}
