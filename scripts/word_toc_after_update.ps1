param([string]$Path, [string]$Out)
$ErrorActionPreference = 'Stop'
$lines = New-Object System.Collections.Generic.List[string]
$w = New-Object -ComObject Word.Application
$w.Visible = $false
$w.DisplayAlerts = 0
$doc = $w.Documents.Open($Path, $false, $false)
try {
    $doc.Repaginate()
    if ($doc.TablesOfContents.Count -gt 0) {
        # 模仿人类：先把整个目录更新一遍（条目+页码都重算），再看结果
        $doc.TablesOfContents.Item(1).Update()
        $doc.Repaginate()
    }
    $lines.Add("TOC_COUNT=" + $doc.TablesOfContents.Count)
    if ($doc.TablesOfContents.Count -gt 0) {
        $rng = $doc.TablesOfContents.Item(1).Range
        $lines.Add("TOC_LAST_PAGE=" + $rng.Information(3))
        $t = $rng.Text
        foreach ($l in ($t -split "`r")) {
            if ($l.Trim() -ne "") { $lines.Add("TOCLINE " + $l.Trim()) }
        }
    }
    $lines.Add("PAGES=" + $doc.ComputeStatistics(2))
    # 正文首页：优先「第 X 章」标题，其次任一「大纲级别 1」段，最后取目录结束后
    # 第一段非空段落（有些文档正文标题既无章号也无大纲级别，但排版上仍是正文）。
    $firstPage = 0
    $fallback = 0
    $firstBody = 0
    $afterToc = 0
    if ($doc.TablesOfContents.Count -gt 0) { $afterToc = $doc.TablesOfContents.Item(1).Range.End }
    foreach ($p in $doc.Paragraphs) {
        if ($p.Range.Start -lt $afterToc) { continue }
        $txt = $p.Range.Text.Trim()
        if ($txt.Length -eq 0) { continue }
        if ($firstBody -eq 0) { $firstBody = $p.Range.Information(3) }
        if ($p.OutlineLevel -eq 1) {
            if ($fallback -eq 0) { $fallback = $p.Range.Information(3) }
            if ($txt -match '^第\s*[0-9一二三四五六七八九十]+\s*章') {
                $firstPage = $p.Range.Information(3)
                $lines.Add("FIRST_HEAD_TEXT=" + $txt)
                break
            }
        }
    }
    if ($firstPage -eq 0) { $firstPage = $fallback }
    if ($firstPage -eq 0) { $firstPage = $firstBody }
    $lines.Add("FIRST_HEAD_PAGE=" + $firstPage)
    $doc.Save()
} finally {
    try { $doc.Close($false) } catch {}
    try { $w.Quit() } catch {}
}
[System.IO.File]::WriteAllLines($Out, $lines, (New-Object System.Text.UTF8Encoding($false)))
"WROTE " + $Out
