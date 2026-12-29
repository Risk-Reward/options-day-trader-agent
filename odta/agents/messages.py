from google.genai import types


def text_content(text: str) -> types.Content:
    """Wrap text for an ADK Event, which does not accept a plain string."""
    return types.Content(role="model", parts=[types.Part(text=text)])
