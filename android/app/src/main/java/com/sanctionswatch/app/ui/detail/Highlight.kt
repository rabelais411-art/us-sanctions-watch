package com.sanctionswatch.app.ui.detail

// Keep the original line endings with each paragraph, including blank lines.
private val paragraphBoundary = Regex("""(?<=\n)(?=[^\r\n])""")

internal fun bilingualText(translation: String, original: String, zhLabel: String, enLabel: String): String {
    if (original.isBlank()) return translation
    val zh = translation.split(paragraphBoundary)
    val en = original.split(paragraphBoundary)
    // Long bills may only be partially translated. Never zip away unmatched text.
    if (zh.size != en.size) return "$zhLabel\n$translation\n\n$enLabel\n$original"
    return buildString {
        for (i in zh.indices) {
            if (i > 0) append('\n')
            append(zh[i])
            if (!zh[i].endsWith('\n')) append('\n')
            append(en[i])
        }
    }
}

data class SearchMatch(val range: IntRange, val blockIndex: Int)

internal fun findMatchesInBlocks(text: String, blocks: List<IntRange>, query: String): List<SearchMatch> {
    val term = query.trim()
    if (term.isEmpty() || blocks.isEmpty()) return emptyList()
    return buildList {
        var block = 0
        var offset = 0
        while (offset < text.length) {
            val start = text.indexOf(term, offset, ignoreCase = true)
            if (start < 0) break
            while (block < blocks.size && start > blocks[block].last) block++
            if (block == blocks.size) break
            offset = start + term.length
            if (start in blocks[block]) add(SearchMatch(start until offset, block))
        }
    }
}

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
