scroll_web_page = {
    "type": "function",
    "function": {
        "name": "scroll_web_page",
        "description": "Retrieve a numbered chunk of a previously retrieved web page.",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Previously retrieved URL.",
                },
                "page": {
                    "type": "integer",
                    "description": "Zero-based page number.",
                },
            },
            "required": ["url", "page"],
        },
    },
}
