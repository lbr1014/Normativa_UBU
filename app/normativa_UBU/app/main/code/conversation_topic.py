"""Extract a short topic from the opening question of a conversation."""

import re
import unicodedata


_CONNECTORS = {"de", "del", "y", "e", "en", "of", "and", "in"}
_STOPWORDS = set("""
    a al algo antes acabo ahora como con cual cuales cuando cuanto da dame debo
    decir del deben dime donde el ella ello es esa ese eso esta estas este estoy
    estos ha hace hay he hola la las le les lo los me mi mis mucho necesito nos
    o os para pedir pero por porque puedo puede pueden puedes que quien quienes
    quiero saber se seria si sobre son su sus te tengo tiene tienen tu un una
    unas uno unos ya yo quisiera queria podria podrias puedes solicitar funciona
    funcionan funcionamiento finalizar finalice finalizado terminar terminado conocer
    the a an how what which who when where can could would should tell me about
    please i have has of is are do does for to my just want know
""".split())
_WORDS = re.compile(r"[^\W_]+(?:[-’'][^\W_]+)*", re.UNICODE)


def extract_conversation_topic(question: str) -> str:
    parts = []
    connector = None
    seen = set()
    for word in _WORDS.findall(question):
        key = "".join(
            letter for letter in unicodedata.normalize("NFKD", word.casefold())
            if not unicodedata.combining(letter)
        )
        if key in _CONNECTORS:
            connector = word.lower() if parts else None
        elif key in _STOPWORDS or len(key) < 2:
            if key not in {"el", "la", "los", "las", "the"}:
                connector = None
        elif key not in seen:
            addition = [connector, word] if connector else [word]
            if parts and len(" ".join(parts + addition)) > 85:
                break
            parts.extend(addition)
            seen.add(key)
            connector = None
            if len(seen) == 6:
                break

    topic = " ".join(parts)
    topic = topic[:85]
    return topic[:1].upper() + topic[1:]
