"""製薬マネー公開の調べ（第1段階）：日本製薬工業協会の会員企業一覧から各社サイトを開き、
『透明性ガイドラインに基づく情報公開』（医療機関等・医療関係者への支払い）のページを探して、
公開の形式と、転載・複製・データベース化などの利用条件の記載を機械的に分類する。
個々の医師の金額は、ここでは取得も掲載もしない（再利用が許される会社が確認できてから次の段階で扱う）。"""
import re
from urllib.parse import urljoin, urlparse

from lib import oc

MEMBERS = "https://www.jpma.or.jp/about/member/company/index.html"
SPARQL = "https://query.wikidata.org/sparql"
KEYS = r"透明性|医療機関等との関係|企業活動と医療機関|Transparency|transparency"
TERMS_LINK = r"利用規約|ご利用にあたって|サイトのご利用|ご利用条件|著作権|Terms of Use|terms"
DENY = r"(転載|複製|二次利用|再配布|データベース化|加工|スクレイピング|自動的に収集|機械的に収集)[^。]{0,40}(禁止|禁じ|できません|ご遠慮|お断り|認めて(い)?ません)"
ALLOW = r"(出典を明記|クリエイティブ・コモンズ|CC BY|自由に(利用|転載)|転載(を)?(許可|可))"
GATE = r"(同意(する|して|の上)|医療関係者の方|会員登録|ログイン|ID|パスワード)"


def text(html):
    return re.sub(r"\s+", " ", re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", html, flags=re.S | re.I))


def members():
    """製薬協の会員会社一覧（社名だけが載っている）から社名を読み、公式サイトのURLは Wikidata の『公式ウェブサイト』（P856）で引く。"""
    html = oc.decode(oc.get(MEMBERS))
    names = []
    for frag in re.findall(r">([^<>]{2,40})<", html):
        n = re.sub(r"\s+", " ", frag).strip()
        if re.search(r"(株式会社|合同会社|研究会|有限会社)$|^株式会社", n) and len(n) <= 30 and n not in names:
            names.append(n)
    oc.check(len(names) >= 40, "会員会社の社名が読めません(%d)" % len(names))
    short = {n: re.sub(r"^(株式会社|一般財団法人)|(株式会社|合同会社|有限会社)$", "", n).strip() for n in names}
    labels = sorted(set(names) | set(short.values()))
    vals = " ".join('"%s"@ja' % n.replace('"', "") for n in labels)
    q = ("SELECT ?name ?site WHERE { VALUES ?name { %s } { ?c rdfs:label ?name } UNION { ?c skos:altLabel ?name } "
         "?c wdt:P856 ?site. }" % vals)
    j = None
    for i in range(4):                       # 問い合わせが長いので POST で送る
        try:
            r = oc._session.post(SPARQL, data={"query": q, "format": "json"}, headers={"Accept": "application/sparql-results+json"}, timeout=300)
            r.raise_for_status()
            j = r.json()
            break
        except Exception as ex:  # noqa
            oc.log("retry wikidata", i + 1, ex)
            import time; time.sleep(10 * (i + 1))
    oc.check(j is not None, "Wikidata に問い合わせできませんでした")
    by = {}
    for b in j["results"]["bindings"]:
        u = b["site"]["value"]
        prev = by.get(b["name"]["value"])
        if not prev or (".jp" in u and ".jp" not in prev):      # 日本のサイトを優先
            by[b["name"]["value"]] = u
    site = {n: by.get(n) or by.get(short[n]) for n in names if by.get(n) or by.get(short[n])}
    oc.log("会員会社", len(names), "公式サイトが分かった", len(site))
    return [(n, site.get(n, "")) for n in names]


HUB = r"企業情報|会社情報|会社概要|サステナビリティ|CSR|コンプライアンス|企業倫理|About|about|Company|company"


def find_page(home):
    try:
        html = oc.decode(oc.get(home, timeout=60, retries=2))
    except oc.DataError:
        return None, ""
    dom = urlparse(home).netloc.split(".", 1)[-1]
    same = lambda u: urlparse(u).netloc.endswith(dom)
    an = oc.anchors(home, r".", html=html)
    cands = [u for u, t, b in an if re.search(KEYS, t) and same(u)]
    for hub in [u for u, t, b in an if re.search(HUB, t) and same(u)][:4]:      # 1段たどる
        try:
            h2 = oc.decode(oc.get(hub, timeout=60, retries=1))
        except oc.DataError:
            continue
        cands += [u for u, t, b in oc.anchors(hub, r".", html=h2) if re.search(KEYS, t) and same(u) and u not in cands]
    for u in cands[:5]:
        try:
            h = oc.decode(oc.get(u, timeout=60, retries=2))
        except oc.DataError:
            continue
        if re.search(r"講師謝金|原稿執筆料", h) or (re.search(r"透明性", h) and re.search(r"医療機関", h)):
            return u, h
    return None, ""


def run():
    rows = []
    for name, home in members():
        page, html = find_page(home) if home else (None, "")
        t = text(html)
        files = oc.links(page, r"\.(pdf|xlsx?|csv)$", html=html) if page else []
        kind = "見つからず" if not page else ("PDF" if any(f.lower().endswith(".pdf") for f in files) else ("Excel/CSV" if files else "Webページ"))
        terms = "記載なし"
        if page:
            texts = [t]
            for tu in [u for u, tx, b in oc.anchors(page, r".", html=html) if re.search(TERMS_LINK, tx)][:2]:   # サイト全体の利用規約も読む
                try:
                    texts.append(text(oc.decode(oc.get(tu, timeout=60, retries=1))))
                except oc.DataError:
                    pass
            allt = " ".join(texts)
            if re.search(DENY, allt):
                terms = "転載・二次利用の制限あり"
            elif re.search(ALLOW, allt):
                terms = "出典明記などで利用可の記載あり"
            elif len(texts) > 1:
                terms = "利用規約に該当の記載なし"
        gate = bool(page and re.search(GATE, t))
        rows.append({"company": name, "company_url": page or home or MEMBERS, "found": "あり" if page else "見つからず", "kind": kind,
                     "terms": terms, "gate": "あり" if gate else "なし", "files": len(files)})
        oc.log(name, kind, terms)
    oc.check(sum(1 for r in rows if r["found"] == "あり") >= 10, "公開ページが見つかった会社が少なすぎます")
    rows.sort(key=lambda r: (r["found"] != "あり", r["terms"], r["company"]))
    cnt = lambda k, v: sum(1 for r in rows if r[k] == v)
    meth = ("日本製薬工業協会の会員企業一覧のリンク先（各社サイトのトップ）から『透明性』『医療機関等との関係』などの語を含むリンクをたどり、"
            "公開ページを特定しました。利用条件は、ページ本文の『転載』『複製』『二次利用』『データベース化』を禁止する文言、"
            "または出典明記で利用を認める文言の有無で機械的に分類しています。最終的な判断は各社の規約本文によります。")
    src = [{"name": "会員会社一覧", "org": "日本製薬工業協会", "url": MEMBERS, "license": "リンク先の確認のみに使用"},
           {"name": "各社の『透明性ガイドラインに基づく情報公開』ページ", "org": "各製薬会社", "url": MEMBERS, "license": "各社の利用条件に従う（本サイトでは金額を転載していません）"}]
    cols = [{"key": "company", "label": "会社（公開ページ）", "label_en": "Company", "type": "link"}, {"key": "found", "label": "公開ページ", "label_en": "Page"},
            {"key": "kind", "label": "形式", "label_en": "Format"}, {"key": "terms", "label": "利用条件の記載", "label_en": "Reuse terms"},
            {"key": "gate", "label": "閲覧前の同意・登録", "label_en": "Click-through"}, {"key": "files", "label": "ファイル数", "label_en": "Files", "type": "num"}]
    R = [{"id": "list", "tab": "各社の公開状況", "tab_en": "Disclosure status", "title": "製薬会社の支払い情報、公開と利用条件", "title_en": "Where and how drug companies publish payments",
          "rows": rows, "columns": cols, "method": meth, "share_label": "company", "share_value": "files", "trend": oc.trend(rows, "terms", len(rows), "社", "社")}]
    meta = {"data_period": oc.today() + " 時点",
            "headline": "製薬協の会員%d社のうち、医師などへの支払いの公開ページを自動で確認できたのは%d社。%d社は閲覧前に同意や登録を求め、%d社は転載・二次利用の制限を記載していました。" % (
                len(rows), cnt("found", "あり"), cnt("gate", "あり"), cnt("terms", "転載・二次利用の制限あり")),
            "stats": [{"label": "調べた会社", "value": len(rows), "unit": "社"}, {"label": "公開ページあり", "value": cnt("found", "あり"), "unit": "社"},
                      {"label": "閲覧前に同意・登録が必要", "value": cnt("gate", "あり"), "unit": "社"}], "sources": src}
    oc.write(meta, R, search=[{"n": r["company"], "s": r["terms"], "u": r["company_url"], "k": [["形式", r["kind"]]]} for r in rows])


if __name__ == "__main__":
    oc.main(run)
