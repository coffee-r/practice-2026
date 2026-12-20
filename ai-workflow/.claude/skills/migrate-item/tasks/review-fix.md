{{review_path}} の findings のうち action が fix で status が open のものを直す。
外部から見える出力（HTTP 応答、DB）を変えるなら、手順 5（GUIDELINES の「既存バグの扱い」）に従う。
直したものは status を fixed、直さなかったものは wontfix にして note に理由を書く。review.json の他の項目（impl_hash など）は変えない。
