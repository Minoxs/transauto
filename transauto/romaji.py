ROWS = {
    "": "あいうえお", "k": "かきくけこ", "g": "がぎぐげご", "s": "さしすせそ", "z": "ざじずぜぞ",
    "t": "たちつてと", "d": "だぢづでど", "n": "なにぬねの", "h": "はひふへほ", "b": "ばびぶべぼ",
    "p": "ぱぴぷぺぽ", "m": "まみむめも", "r": "らりるれろ",
}
SYLLABLES = {kana: consonant + vowel for consonant, row in ROWS.items() for kana, vowel in zip(row, "aiueo")}
SYLLABLES |= {
    "し": "shi", "じ": "ji", "ち": "chi", "つ": "tsu", "ぢ": "ji", "づ": "zu", "ふ": "fu",
    "や": "ya", "ゆ": "yu", "よ": "yo", "わ": "wa", "ゐ": "i", "ゑ": "e", "を": "o", "ん": "n", "ゔ": "vu",
    "ぁ": "a", "ぃ": "i", "ぅ": "u", "ぇ": "e", "ぉ": "o", "ゃ": "ya", "ゅ": "yu", "ょ": "yo", "ゎ": "wa",
    "うぃ": "wi", "うぇ": "we", "うぉ": "wo", "しぇ": "she", "じぇ": "je", "ちぇ": "che",
    "てぃ": "ti", "でぃ": "di", "とぅ": "tu", "どぅ": "du", "でゅ": "dyu", "てゅ": "tyu",
    "つぁ": "tsa", "つぃ": "tsi", "つぇ": "tse", "つぉ": "tso",
    "ふぁ": "fa", "ふぃ": "fi", "ふぇ": "fe", "ふぉ": "fo", "ふゅ": "fyu",
    "ゔぁ": "va", "ゔぃ": "vi", "ゔぇ": "ve", "ゔぉ": "vo",
}
for kana in "きぎにひびぴみり":
    SYLLABLES |= {kana + small: SYLLABLES[kana][0] + "y" + vowel for small, vowel in zip("ゃゅょ", "auo")}
for kana in "しじちぢ":
    SYLLABLES |= {kana + small: SYLLABLES[kana][:-1] + vowel for small, vowel in zip("ゃゅょ", "auo")}


def romanize(hiragana):
    result = ""
    doubled = False
    index = 0
    while index < len(hiragana):
        char = hiragana[index]
        if char == "っ":
            doubled = True
            index += 1
            continue
        if char == "ー":
            result += result[-1] if result and result[-1] in "aiueo" else ""
            index += 1
            continue
        size = 2 if hiragana[index : index + 2] in SYLLABLES and index + 1 < len(hiragana) else 1
        syllable = SYLLABLES.get(hiragana[index : index + size], char)
        if doubled and syllable[0] not in "aiueon":
            result += "t" if syllable.startswith("ch") else syllable[0]
        if result.endswith("n") and hiragana[index - 1] == "ん" and syllable[0] in "aiueoy":
            result += "'"
        result += syllable
        doubled = False
        index += size
    return result
