param(
    [string]$DocPath = (Join-Path $PSScriptRoot "test-boundaries.docx"),
    [string]$OutPath = (Join-Path $PSScriptRoot "com-api-probe.txt")
)
$ErrorActionPreference = "Continue"
$path = $DocPath
$out = $OutPath
"=== WPS COM API PROBE ===" | Set-Content -LiteralPath $out -Encoding utf8
$app = $null
$doc = $null
try {
    $app = New-Object -ComObject Word.Application
    $app.Visible = $false
    $app.DisplayAlerts = 0
    $doc = $app.Documents.Open($path, $false, $true)
    "APP name=$($app.Name) version=$($app.Version)" | Add-Content -LiteralPath $out -Encoding utf8
    "DOC name=$($doc.Name)" | Add-Content -LiteralPath $out -Encoding utf8
    "Content.Start=$($doc.Content.Start) Content.End=$($doc.Content.End)" | Add-Content -LiteralPath $out -Encoding utf8
    "Paragraphs.Count=$($doc.Paragraphs.Count)" | Add-Content -LiteralPath $out -Encoding utf8
    "Tables.Count=$($doc.Tables.Count)" | Add-Content -LiteralPath $out -Encoding utf8
    for ($i = 1; $i -le [Math]::Min(8, $doc.Paragraphs.Count); $i++) {
        $p = $doc.Paragraphs.Item($i)
        $r = $p.Range
        $text = (($r.Text -replace "`r", "\r") -replace "`n", "\n") -replace "`a", "\a"
        "P$i start=$($r.Start) end=$($r.End) text=[$text]" | Add-Content -LiteralPath $out -Encoding utf8
    }
    if ($doc.Tables.Count -ge 1) {
        $table = $doc.Tables.Item(1)
        "TABLE1 start=$($table.Range.Start) end=$($table.Range.End) rows=$($table.Rows.Count) cols=$($table.Columns.Count)" | Add-Content -LiteralPath $out -Encoding utf8
        for ($r = 1; $r -le $table.Rows.Count; $r++) {
            $row = $table.Rows.Item($r)
            for ($c = 1; $c -le $row.Cells.Count; $c++) {
                $cell = $row.Cells.Item($c)
                $cr = $cell.Range
                $ctext = (($cr.Text -replace "`r", "\r") -replace "`a", "\a")
                "CELL row=$r item=$c RowIndex=$($cell.RowIndex) ColumnIndex=$($cell.ColumnIndex) start=$($cr.Start) end=$($cr.End) text=[$ctext]" | Add-Content -LiteralPath $out -Encoding utf8
            }
        }
    }
    if ($doc.Sections.Count -ge 1) {
        $section = $doc.Sections.Item(1)
        "SECTION headers=$($section.Headers.Count) footers=$($section.Footers.Count)" | Add-Content -LiteralPath $out -Encoding utf8
        for ($i = 1; $i -le $section.Headers.Count; $i++) {
            try {
                $hr = $section.Headers.Item($i).Range
                "HEADER $i start=$($hr.Start) end=$($hr.End) text=[$(($hr.Text -replace "`r", "\r"))]" | Add-Content -LiteralPath $out -Encoding utf8
            } catch { "HEADER $i ERR $($_.Exception.Message)" | Add-Content -LiteralPath $out -Encoding utf8 }
        }
        for ($i = 1; $i -le $section.Footers.Count; $i++) {
            try {
                $fr = $section.Footers.Item($i).Range
                "FOOTER $i start=$($fr.Start) end=$($fr.End) text=[$(($fr.Text -replace "`r", "\r"))]" | Add-Content -LiteralPath $out -Encoding utf8
            } catch { "FOOTER $i ERR $($_.Exception.Message)" | Add-Content -LiteralPath $out -Encoding utf8 }
        }
    }
    $p3 = $doc.Paragraphs.Item(3).Range
    "P3.InlineShapes.Count=$($p3.InlineShapes.Count)" | Add-Content -LiteralPath $out -Encoding utf8
    if ($p3.InlineShapes.Count -ge 1) {
        $shape = $p3.InlineShapes.Item(1)
        "P3.INLINE1 start=$($shape.Range.Start) end=$($shape.Range.End) type=$($shape.Type)" | Add-Content -LiteralPath $out -Encoding utf8
    }
    "P3.Hyperlinks.Count=$($p3.Hyperlinks.Count)" | Add-Content -LiteralPath $out -Encoding utf8
    $p4 = $doc.Paragraphs.Item(4).Range
    "P4.InlineShapes.Count=$($p4.InlineShapes.Count)" | Add-Content -LiteralPath $out -Encoding utf8
    if ($p4.InlineShapes.Count -ge 1) {
        $shape = $p4.InlineShapes.Item(1)
        "P4.INLINE1 start=$($shape.Range.Start) end=$($shape.Range.End) type=$($shape.Type)" | Add-Content -LiteralPath $out -Encoding utf8
    }
    "P4.Hyperlinks.Count=$($p4.Hyperlinks.Count)" | Add-Content -LiteralPath $out -Encoding utf8
} catch {
    "PROBE_ERROR: $($_.Exception.Message)" | Add-Content -LiteralPath $out -Encoding utf8
} finally {
    if ($doc) { try { $doc.Close(0) } catch {} }
    if ($app) { try { $app.Quit() } catch {} }
    [System.Runtime.InteropServices.Marshal]::ReleaseComObject($doc) | Out-Null
    [System.Runtime.InteropServices.Marshal]::ReleaseComObject($app) | Out-Null
}
Get-Content -LiteralPath $out -Encoding utf8