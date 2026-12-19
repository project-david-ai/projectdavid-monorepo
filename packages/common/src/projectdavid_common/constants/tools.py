PLATFORM_TOOLS = [
    "code_interpreter",
    "file_search",
    "web_search",
    "search_web_page",
    "scroll_web_page",
    "read_web_page",
    "perform_web_search",
    "vector_store_search",
    "computer",
    # The coding tool's type (spec 016); its functions are terminal and file_editor.
    "coding",
    # "delegate_research_task",
    # "delegate_engineer_task",
    # "read_scratchpad",
    # "update_scratchpad",
    # "append_scratchpad",
]

TOOLS_ID_MAP = {
    "code_interpreter": "tool_79YkQEz5cDwpJjnR7oJ80D",
    "web_search": "tool_BiIwycpLo1n5Dh6BHN01v8",
    "vector_store_search": "tool_MCaJpXJU3eW6vaMUybEf6i",
    "computer": "tool_PJQ6VcnkmRCMankObjtRcn",
}

SPECIAL_CASE_TOOL_HANDLING = ["computer", "code_interpreter"]
