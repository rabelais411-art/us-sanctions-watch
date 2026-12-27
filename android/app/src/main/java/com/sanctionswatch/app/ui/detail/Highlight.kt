package com.sanctionswatch.app.ui.detail

/** Literal UTF-16 ranges, leftmost first. At the same offset the longest term wins. */
internal fun highlightRanges(text: String, keywords: Set<String>): List<IntRange> {
    if (text.isEmpty() || keywords.isEmpty()) return emptyList()

    fun key(c: Char) = c.uppercaseChar().lowercaseChar()
    val terms = keywords.map { it.trim() }
        .filter { it.isNotEmpty() }
        .sortedByDescending { it.length }
        .groupBy { key(it.first()) }
    if (terms.isEmpty()) return emptyList()

    val ranges = mutableListOf<IntRange>()
    var offset = 0
    while (offset < text.length) {
        val match = terms[key(text[offset])]?.firstOrNull { term ->
            text.regionMatches(offset, term, 0, term.length, ignoreCase = true)
        }
        if (match == null) {
            offset++
        } else {
            val end = offset + match.length
            ranges.add(offset until end)
            offset = end
        }
    }
    return ranges
}

/**
 * Bound the layout cost of a long bill. Split after a natural break when possible,
 * retaining every character so the ranges still address the original document.
 */
internal fun readingBlocks(text: String): List<IntRange> = buildList {
    var start = 0
    while (start < text.length) {
        val limit = minOf(start + 4_000, text.length)
        var end = limit
        var breaks = 0
        var lastBreak = -1
        var lastSpace = -1
        for (i in start until limit) {
            if (text[i].isWhitespace()) lastSpace = i + 1
            if (text[i] == '\n') {
                lastBreak = i + 1
                if (++breaks >= 96) {
                    end = lastBreak
                    break
                }
            }
        }
        if (end == limit && limit < text.length) {
            end = when {
                lastBreak > start + 2_000 -> lastBreak
                lastSpace > start + 2_000 -> lastSpace
                else -> limit
            }
            if (text[end - 1].isHighSurrogate() ||
                (text[end - 1] == '\r' && text[end] == '\n')
            ) end--
        }
        add(start until end)
        start = end
    }
}
