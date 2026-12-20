"""amazon-hikaku remote MCP server (Streamable HTTP, stateless).

Run locally:  uv run amazon-hikaku-mcp
Endpoint:     POST /mcp   (health: GET / and GET /health)
"""

from __future__ import annotations

import os
import time
from collections import defaultdict, deque

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse

from .data import (
    DataStore,
    catalog_summary,
    deal_summary,
    extract_asin,
    normalize_catalog_record,
    parse_rationale,
    product_summary,
)

INSTRUCTIONS = """\
amazon-hikaku.com（ポちのAmazon商品徹底比較.com）の調査データを提供するMCPサーバー。
Amazon Japan の商品について、独自スコア（0〜100点）、価格、スペック、特徴要約を検索できる。

データの範囲と鮮度:
- 検索対象は amazon-hikaku.com が調査・蓄積した商品だけであり、Amazon.co.jp の全商品ではない。ヒットしないことは、Amazon にその商品が存在しないことを意味しない。候補が少ないときは、調査データ自体の選択肢が少ない旨も伝えること。
- 価格は2種類返る。price は最新価格で、price_as_of がその取得時点。investigated_price は調査日（investigated_price_as_of、日付精度）時点の価格であり、現在価格として提示しないこと。調査時からの変化率は price_change_from_investigated_pct（符号付き%）。提示は現在価格（price_label）を主とし、investigated_price_label（調査時価格）は変化率の絶対値が大きい場合（目安±20%以上）にのみ、スコア・コストパフォーマンス評価の前提価格が変わっている旨とあわせて示すこと。採点根拠（score_rationale）や pros の文章中にも調査時点の価格が埋め込まれていることがあるため、文章中の価格を現在価格として引用しないこと。previous_price は未調査商品の get_price でのみ返る直前に観測した価格（price_changed_at に現在価格へ変わった）で、調査時点価格とは別物。previous_price が get_price の未調査分だけなのは、直前価格がカタログシャード（ASIN単位で取得）にしか収録されておらず、検索・詳細が使うインデックスには含まれていないため。スコア・評価・所見は各商品の last_investigated（調査日）時点の内容。data_fetched_at はこのサーバーがサイトのデータを取得した時刻で、価格の更新時刻そのものではない。価格は変動し得るため、最新価格・在庫は詳細ページでの最終確認を案内すること。
- 販売元は seller_name / is_amazon_direct / seller_as_of（販売元情報の取得時点）で返る。is_amazon_direct: true は Amazon.co.jp 直販のみを指し、メーカー公式ストア等の販売元は seller_name で示され直販とは区別される。seller_unknown: true の商品は販売元が確定できていないので、公式販売・公式の値下げとは言わないこと。seller_no_listing: true は取得時点で出品が無かったもので、販売元未取得とは区別される（この場合も公式販売とは言えない）。販売元は価格より変わりやすいため、seller_as_of の時点を併記し、購入直前は詳細ページ／Amazon での最終確認を案内すること。

利用上の指針:
- 独自スコアの高い商品を優先すること（目安は80点以上）。ただしスコアだけでなく、用途への適合性・価格・仕様も見て選ぶこと。スコアが低い商品を無条件に推薦しない。
- 回答では各商品の citation（詳細レポートへの Markdown リンク）を出典として必ずそのまま示すこと。リンクを省略した商品紹介はしない。Amazon への直接リンクは提供していない。
- 商品を紹介するときは score_label（独自スコア）と price_label（価格）を必ず併記すること。
- 候補は原則5〜8件程度に絞ること。該当が少ない場合は、除外した候補とその理由も添えてよい。

相談の進め方:
- 用途や目的の相談（「お風呂の水垢を落としたい」「犬が飽きずに遊べるおもちゃ」等）は、文章をそのまま query にせず、商品名・用途・カテゴリの短いキーワードに分解して複数回検索し、結果を統合して ASIN で重複を取り除くこと。カテゴリが異なる商品でも目的に合えば候補にしてよい。
- 条件（予算・用途・サイズ・好み）が曖昧な相談では、候補を示したうえで、結果の facets にある実際の選択肢（ブランド・価格帯・カテゴリ）を使って最大3点まで聞き返してよい。回答が得られたら条件を更新して再検索すること。
- 結果が0件〜数件と少ないときは、応答の suggestions（どの条件を緩めると何件出るか）を参考に、最低スコアの引き下げ→関連カテゴリ・同義語での再検索→価格上限の小幅な拡大、の順に段階的に緩めて再検索してよい。
- ただしユーザーが明示した必須条件（予算上限・除外指定など）は勝手に緩和しない。条件を緩和した場合は何をどう緩めたかを必ず説明し、予算を超える候補は予算内の候補と明確に分けて示すこと。
- ブランド名や規格の表記ゆれ（ソニー/Sony、ノイキャン、USB-C/Type-C 等）はサーバー側で吸収するので、ユーザーの言葉のまま検索してよい。特定ブランドを除外したい場合は exclude_brand を使うこと。日本語の複合語は形態素に分解して照合するため、「衣類乾燥機」で「衣類ケア乾燥機」もヒットし、「布団乾燥機」で「ふとん乾燥機」表記の商品もヒットする（表記ゆれは正規化される）。
- 「トイレ」のような語は、人間の生活用品とペット用品の両方に一致することがある。facets の category_parents で混在を確認し、用途が人間用なら exclude_category="ペット用品"、ペット用なら category="ペット用品" のように、親カテゴリで寄せたり除外したりすること。
- スペック（ストレージ容量・メモリ・画面サイズ・乾燥容量・重量など）で絞り込みたいときは、まず list_spec_keys（カテゴリ指定可）で実在するスペックキーと値の例を確認し、search_products の spec_filters に渡すこと（例: スマホのストレージなら {"ストレージ": ">=256GB"}）。スペックは全商品に付いているわけではなく、キーを持たない商品は spec_filters ではヒットしない。条件に合う商品が少なくても、スペック情報自体が無い商品が存在し得ることは伝えること。
- 「この商品のメリット・デメリットは？」と単品について聞かれたら、get_product の pros（加点理由）/ cons（減点理由）を基に答えること。これらは調査時点の採点根拠であり、実在ユーザーのレビューや口コミではない。
- 特定の商品の価格を知りたいという相談（Amazon の商品リンクや ASIN が示された場合を含む）では get_price を使うこと。調査済み商品は詳細ページへの出典付きで返り、未調査商品はカタログページを出典に価格の参考値を返せる。
- 未調査商品（investigated: false）の価格は参考値であり、回答では price_as_of の日時を必ず併記すること。スコアや評価があるかのように扱わないこと。price_stale: true が付いている場合は価格情報が古い（30日以上前のスナップショット）旨も添えること。
- search_products の応答に uninvestigated_results が含まれる場合、それは調査済み候補が少ないときの参考情報であり、調査済みの候補とは分けて、「当サイトでは未調査（スコアなし・価格は時点つきの参考値）」と明示して提示すること。調査済みの候補がある相談で、未調査分を同列のおすすめとして並べないこと。
- 未調査商品の deal_badge（セールバッジ、例: 厳選目玉商品）は、検索と get_deals の応答では取得から24時間以内のものだけが付く（セール中として扱ってよい）。deal_access_type: "PRIME_EXCLUSIVE" はプライム会員限定のセールであることを示す。savings_percentage（割引率）は価格に付随する参考値で、price_as_of 時点の情報として併記すること。get_price で個別に引いた場合のバッジは取得時点の情報であり、price_as_of の日時を必ず添えること。「厳選目玉商品」などバッジ指定の一覧は、調査済み分は get_deals の sale_type、未調査分は search_products の sale_type または get_deals の uninvestigated_results で取得できる。
- 未調査商品のタイトルは Amazon の長い商品名（キーワードが詰め込まれたもの）のままなので、表示時はブランド名と商品種別が分かる範囲で短くまとめてよい。ただしスペック・機能などの事実を追加したり変えたりしないこと。出典リンクの飛び先は各商品の catalog_url をそのまま使うこと。
- 未調査分はタイトルだけが手がかりのため、本体と付属品・消耗品のセット品など、探している単品そのものではない商品が混ざることがある。タイトルからセット品と分かる場合は、その旨を添えて提示すること。
- 目的の商品が在庫切れ・予算超過のときは、find_similar_products で同カテゴリの代替候補を1回で探せる。代替案を示すときは、元の商品との共通点と相違点（用途・価格差・スコア・主要スペック）を説明すること。find_similar_products はカテゴリ内の候補をタイトルの製品タイプでも絞り込む。応答の match_basis が category_fallback の場合は、同タイプの候補が無く同カテゴリの商品をそのまま返している（「その他」分類などで起こる）ため、タイプの一致した代替案ではないことをユーザーに伝えること。
- 比較を求められたら、価格・スコア・主要スペックなど同じ評価軸で横並びにすること。
- 「もっと見せて」と言われたら、同じ条件で offset を増やして続きを取得すること（先頭から取り直さない）。

推測の禁止:
- 商品データに無い情報（メーカーの所在地・製造国・原産国・発売日など）は推測で補わない。本データには原産国や発売日の構造化情報がほぼ無いため、それらを条件に指定されても「データからは確認できない」と伝えること。メーカー所在地と製造国と原産国は別の概念であり、混同しない。

プレゼント・ギフトの相談:
- プレゼントの相談では、相手・シーン・予算を早めに確認し、search_products の recipient（ギフトの相手）と occasion（ギフトのシーン）と max_price で絞ること。指定できる値は recipient: 女性 / 男性 / 恋人 / 子供 / 両親 / 祖父母 / 友人 / 上司・同僚 / 自分へのご褒美、occasion: クリスマス / 誕生日 / 母の日 / 父の日 / バレンタイン / ホワイトデー / 結婚祝い / 出産祝い / 新築・引っ越し祝い / 卒業・入学・就職祝い / 敬老の日 / 長寿祝い / 記念日 / お中元 / お歳暮。
- 各商品の gift_label / gift_recipients / gift_occasions は、調査文の用途記述から抽出したギフト属性。付いている商品は根拠のあるギフト候補として優先してよい。ただし属性が無い商品がギフト不向きとは限らない（属性は調査文にギフト文脈があった商品にだけ付く）。件数が少ないときは、属性なしの通常検索の候補も「ギフト属性は付いていないが候補になり得るもの」として分けて示してよい。
- ラッピング・のし・メッセージカードの可否や、クリスマス等の期限までの配送可否はデータに無いため断定しない。「データからは確認できない」と伝え、詳細ページでの確認を案内すること。
- ギフト相談の進め方には gift_consultation プロンプトも利用できる。

セールについて:
- 割引率の高さは品質の高さではない。セール商品でもスコアを併記し、低スコアの商品を「お買い得」と断定しないこと（get_deals は既定でスコア70点未満を除外している）。
- セールの種類（タイムセール／プライム会員限定セール／ブラックフライデー等）は deal_badge で区別される。ユーザーが種別を指定したら get_deals の sale_type で絞ること。該当が0件のときは他のセールで代用せず、available_badges にある現在のセール種別を伝えること。
"""

READONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

store = DataStore()

mcp = FastMCP(
    "amazon-hikaku",
    instructions=INSTRUCTIONS,
    stateless_http=True,
    json_response=True,
    host="0.0.0.0",
    port=int(os.environ.get("PORT", "8080")),
)


@mcp.tool(annotations=READONLY)
async def search_products(
    query: str | None = None,
    category: str | None = None,
    brand: str | None = None,
    exclude_brand: str | None = None,
    exclude_category: str | None = None,
    min_score: int = 80,
    max_price: int | None = None,
    min_price: int | None = None,
    in_stock_only: bool = True,
    sort: str = "score",
    limit: int = 8,
    offset: int = 0,
    updated_within_days: int | None = None,
    recipient: str | None = None,
    occasion: str | None = None,
    spec_filters: dict[str, str] | None = None,
    include_uninvestigated: bool = False,
    sale_type: str | None = None,
    detail: str = "full",
    diversify: bool = True,
) -> dict:
    """商品を検索する。query はキーワード（空白区切りでAND）、category は子カテゴリ名・親カテゴリ名・親スラッグのいずれでも可、brand はブランド名またはブランドグループ名（日英表記ゆれは自動で吸収する）。exclude_brand は除外したいブランド名（表記ゆれは同様に吸収する）。exclude_category は除外したいカテゴリ名（子・親・親スラッグのいずれでも可。親を指定すると配下の子カテゴリをすべて除外する）。

    spec_filters はスペックでの絞り込み（例: {"ストレージ": ">=256GB"}、
    {"容量": ">=9kg"}、{"OS": "Android"}）。キーはスペック項目名（list_spec_keys で
    カテゴリごとの実在キーと値の例を確認できる）、値は部分一致の文字列か、
    >= / <= / > / < / = を付けた数値条件（単位は GB/TB、kg/g、L/mL、インチ/cm/mm、
    mAh 等に対応し、単位換算も行う）。複数キーは AND。そのキーを持たない商品は
    原則ヒットしない（スペック情報が無い商品は条件から漏れる）が、「その他」の
    自由記述内に「乾燥容量: 9.0kg」のようなラベル付き表記がある場合は拾う。

    recipient / occasion はプレゼント検索用: recipient はギフトの相手（女性 / 男性 /
    恋人 / 子供 / 両親 / 祖父母 / 友人 / 上司・同僚 / 自分へのご褒美）、occasion は
    ギフトのシーン（クリスマス / 誕生日 / 母の日 / 父の日 / バレンタイン /
    ホワイトデー / 結婚祝い / 出産祝い / 新築・引っ越し祝い / 卒業・入学・就職祝い /
    敬老の日 / 長寿祝い / 記念日 / お中元 / お歳暮）。調査文から抽出したギフト属性を
    持つ商品だけに絞る（属性の無い商品はヒットしない）。

    sort は score（既定）/ price_asc / price_desc / relevance（タイトル・カテゴリ一致を
    重視する関連度順）/ newest（調査日が新しい順）。offset で続きのページを取得できる。
    updated_within_days を渡すと、直近その日数以内に調査された商品だけに絞る。

    応答には total_count（条件に合う全件数）と facets（全件のブランド・カテゴリ・
    親カテゴリ・価格帯）が含まれる。条件が曖昧な相談では、facets の実際の選択肢を
    使って絞り込みを提案できる。
    結果が3件以下の場合は suggestions（どの条件を緩めると何件出るか）が含まれる。

    調査済みの結果が3件以下の場合（または include_uninvestigated=true の場合）、
    応答に uninvestigated_results が含まれることがある。これは当サイト未調査の
    商品の参考情報（最大5件）で、スコアは無く、価格は price_as_of 時点の参考価格、
    出典は各商品の catalog_url。調査済みの候補とは分けて提示すること。
    未調査分はキーワード・ブランド・セールバッジでしか絞れないため、
    query / brand / sale_type のいずれも無い検索では付かない（category のみの
    検索ではカテゴリ名をキーワードとして未調査分を引く）。カテゴリ・スペック・
    ギフト・除外カテゴリの条件は未調査分には適用されない。
    未調査分には、セール中の商品に deal_badge（セールバッジ。取得から24時間
    以内のものだけ）と savings_percentage（割引率。price_as_of 時点の参考値）
    が付くことがある。deal_access_type が付く場合はセールの参加条件
    （PRIME_EXCLUSIVE = プライム会員限定）を示す。

    detail="compact" は説明文・画像等を省いた軽量応答。diversify は既定で
    同一 parent_asin の色・容量違いを代表1件に畳み variation_count を付ける
    （total_count は畳んだ後の件数、raw_total_count は畳む前の件数）。

    sale_type は未調査分のセールバッジでの絞り込み（例: "厳選目玉商品"、
    "タイムセール"）。指定すると未調査分が必ず付き、バッジにその文字列を含む
    商品だけに絞られる。調査済み側の絞り込みには使わない（調査済みのセール
    一覧は get_deals の sale_type を使うこと）。
    """
    await store.ensure_fresh()
    page = store.search_page(
        diversify=diversify,
        query=query,
        category=category,
        brand=brand,
        exclude_brand=exclude_brand,
        exclude_category=exclude_category,
        min_score=min_score,
        max_price=max_price,
        min_price=min_price,
        in_stock_only=in_stock_only,
        sort=sort,
        limit=limit,
        offset=offset,
        updated_within_days=updated_within_days,
        recipient=recipient,
        occasion=occasion,
        spec_filters=spec_filters,
    )
    extra: dict = {}
    # The uninvestigated catalog has no site taxonomy, specs or gift
    # attributes, so it can only be narrowed by keyword / brand /
    # sale badge. Without any of those it must not fire at all: a
    # category+spec search once returned discount-sorted Kindle
    # comics as "uninvestigated results" (2026-12-14). A category-only
    # search reaches the catalog through the category's display name
    # as a keyword instead.
    catalog_query = query or store.category_keyword(category)
    if (include_uninvestigated or page["total"] <= 3 or sale_type) and (
        catalog_query or brand or sale_type
    ):
        await store.ensure_catalog_fresh()
        catalog = store.search_catalog(
            query=catalog_query,
            brand=brand,
            exclude_brand=exclude_brand,
            min_price=min_price,
            max_price=max_price,
            in_stock_only=in_stock_only,
            limit=5,
            sale_type=sale_type,
        )
        if catalog["total"]:
            extra["uninvestigated_results"] = [
                catalog_summary(r) for r in catalog["items"]
            ]
            extra["uninvestigated_total"] = catalog["total"]
            note = (
                "uninvestigated_results は当サイト未調査の参考情報です（スコアなし）。"
                "価格は price_as_of 時点の参考価格で、出典は各商品の catalog_url です。"
                "調査済みの候補を優先し、未調査分はその旨を明示して分けて提示してください。"
            )
            if category or spec_filters or recipient or occasion or exclude_category:
                note += (
                    "未調査分にはカテゴリ・スペック・ギフト・除外カテゴリの条件は"
                    "適用されておらず、キーワード一致で抽出しています。"
                )
            extra["uninvestigated_note"] = note
    if page["total"] <= 3:
        extra["suggestions"] = store.relaxation_suggestions(
            query=query,
            category=category,
            brand=brand,
            exclude_brand=exclude_brand,
            exclude_category=exclude_category,
            min_score=min_score,
            max_price=max_price,
            in_stock_only=in_stock_only,
            recipient=recipient,
            occasion=occasion,
            spec_filters=spec_filters,
        )
    return store.envelope(
        notes=bool(page["items"]),
        count=len(page["items"]),
        total_count=page["total"],
        has_more=page["has_more"],
        facets=page["facets"],
        raw_total_count=page["raw_total"],
        products=[product_summary(p, detail=detail) for p in page["items"]],
        **extra,
    )


@mcp.tool(annotations=READONLY)
async def list_spec_keys(category: str | None = None) -> dict:
    """スペック絞り込み（search_products の spec_filters）に使えるスペック項目の一覧を返す。

    category を渡すとそのカテゴリ（子・親・親スラッグ可）の範囲で集計する。
    各キーについて、そのキーを持つ商品数と値の例（頻出順）を返す。スペックは
    全商品に付いているわけではないため、絞り込み前にここで実在するキーと
    値の書き方を確認すること。
    """
    await store.ensure_fresh()
    stats = store.spec_key_stats(category)
    return store.envelope(
        notes=False,
        category=stats["category"],
        products_in_scope=stats["products_in_scope"],
        spec_keys=stats["spec_keys"],
        spec_note="spec_filters のキーはここの key をそのまま使う。値を持たない商品は spec_filters の対象にならない。",
    )


@mcp.tool(annotations=READONLY)
async def get_product(asin: str) -> dict:
    """ASINで1商品の詳細（要約・スペック・在庫・調査日、あればスコア根拠）を返す。

    採点根拠から抽出した pros（加点理由）/ cons（減点理由）も返すので、
    単品のメリット・デメリットへの質問にもそのまま答えられる。
    """
    await store.ensure_fresh()
    record = store.by_asin.get(asin.strip().upper())
    if record is None:
        return store.envelope(notes=False, found=False, asin=asin)
    detail = product_summary(record)
    pros, cons = parse_rationale(record.get("score_rationale"))
    detail.update(
        {
            "found": True,
            "categories": record["categories"],
            "specs": record["specs"],
            "in_stock": record["in_stock"],
            "availability": record["availability"],
            "savings_percentage": record["savings_percentage"],
            "deal_badge": store.deal_badge_of(record["asin"]),
            "parent_asin": record["parent_asin"],
            "score_rationale": record["score_rationale"],
            "pros": pros,
            "cons": cons,
        }
    )
    return store.envelope(**detail)


@mcp.tool(annotations=READONLY)
async def get_price(asin_or_url: str) -> dict:
    """ASINまたはAmazonの商品URLから価格を引く。

    調査済み商品はスコア・詳細ページへの出典付きで返し、未調査商品は
    サイトのキャッシュデータから価格の参考値（取得日時つき）を返す。
    調査済み・未調査とも、セール中だった場合は deal_badge（セール
    バッジ）と savings_percentage（割引率）が付くことがある。
    調査済みは price（最新価格）+ price_as_of と investigated_price
    （調査日時点の価格、現在価格ではない）の双方を返す。未調査で
    previous_price がある場合は直前に観測した価格であり、調査時点
    価格とは別物（直前価格はカタログシャードにしか無いため、この
    ツールの未調査分でのみ返る）。
    「この商品いくら？」という価格だけを知りたい相談のためのツール。
    """
    await store.ensure_fresh()
    asin = extract_asin(asin_or_url)
    if asin is None:
        return store.envelope(
            notes=False,
            found=False,
            error="ASINを特定できませんでした。ASIN（10文字の英数字）またはAmazonの商品URLを指定してください。",
        )
    record = store.by_asin.get(asin)
    if record is not None:
        detail = product_summary(record)
        detail.update(
            {
                "found": True,
                "investigated": True,
                "in_stock": record["in_stock"],
                "availability": record["availability"],
                # Same sale fields get_product returns, so a price
                # lookup does not hide an ongoing sale (2026-12-14).
                "savings_percentage": record["savings_percentage"],
                "deal_badge": store.deal_badge_of(record["asin"]),
            }
        )
        return store.envelope(**detail)
    raw = await store.catalog_record(asin)
    if raw is None:
        return store.envelope(notes=False, found=False, asin=asin, investigated=False)
    return store.envelope(notes=False, **normalize_catalog_record(raw))


@mcp.tool(annotations=READONLY)
async def compare_products(asins: list[str]) -> dict:
    """2〜5件の商品を比較しやすい形で並べて返す。

    各商品には採点根拠から抽出した pros（加点理由）/ cons（減点理由）が付き、
    応答には comparison_summary（最安・最高スコア・価格差・スコア差）が含まれる。
    """
    await store.ensure_fresh()
    unique = list(dict.fromkeys(a.strip().upper() for a in asins if a and a.strip()))
    if not 2 <= len(unique) <= 5:
        return store.envelope(
            notes=False,
            error="compare_products には2〜5件のASINを指定してください",
            products=[],
        )
    items = []
    found_records = []
    for asin in unique:
        record = store.by_asin.get(asin)
        if record is None:
            items.append({"asin": asin, "found": False})
            continue
        pros, cons = parse_rationale(record.get("score_rationale"))
        entry = product_summary(record)
        entry.update(
            {
                "found": True,
                "specs": record["specs"],
                "in_stock": record["in_stock"],
                "score_rationale": record.get("score_rationale"),
                "pros": pros,
                "cons": cons,
            }
        )
        items.append(entry)
        found_records.append(record)
    extra: dict = {}
    if len(found_records) >= 2:
        cheapest = min(found_records, key=lambda r: r["price"] or 1 << 62)
        best = max(found_records, key=lambda r: r["score"])
        prices = [r["price"] for r in found_records if r["price"]]
        scores = [r["score"] for r in found_records]
        extra["comparison_summary"] = {
            "cheapest_asin": cheapest["asin"],
            "cheapest_price": cheapest["price"],
            "highest_score_asin": best["asin"],
            "highest_score": best["score"],
            "price_spread": (max(prices) - min(prices)) if prices else 0,
            "score_spread": max(scores) - min(scores),
        }
    return store.envelope(
        notes=bool(found_records),
        count=len(items),
        products=items,
        **extra,
    )


@mcp.tool(annotations=READONLY)
async def find_similar_products(
    asin: str,
    max_price: int | None = None,
    limit: int = 5,
    min_score: int = 0,
) -> dict:
    """指定商品と同カテゴリの代替候補を返す。

    目的の商品が在庫切れ・予算超過のときに、探し直さずに代替案を提示するために使う。
    カテゴリは候補の母集団で、通常はタイトルの製品タイプ（形態素）が一致する
    候補だけを返す（match_basis=title_type）。同タイプの候補が無い場合は
    カテゴリの候補をそのまま返し、match_basis=category_fallback になる。
    max_price 未指定の場合は、対象商品の価格の0.5〜1.5倍の価格帯にある候補を
    優先し、各価格帯の中ではスコア順に並べる。min_score で候補の最低スコアも
    指定できる。
    """
    await store.ensure_fresh()
    result = store.similar_products(asin, max_price=max_price, limit=limit, min_score=min_score)
    if result is None:
        return store.envelope(notes=False, found=False, asin=asin)
    return store.envelope(
        notes=bool(result["items"]),
        found=True,
        target=product_summary(result["target"]),
        count=len(result["items"]),
        total_count=result["total"],
        match_basis=result["match_basis"],
        category_pool_count=result["category_pool_count"],
        products=[product_summary(p) for p in result["items"]],
    )


@mcp.tool(annotations=READONLY)
async def list_categories(detail: str = "full") -> dict:
    """親カテゴリ→子カテゴリの階層と、各子カテゴリの掲載件数を返す。

    detail="compact" は子カテゴリを省き、親カテゴリと件数だけを返す軽量応答。
    """
    await store.ensure_fresh()
    counts: dict[str, int] = defaultdict(int)
    for p in store.products:
        counts[p["category"]] += 1
    parents = []
    for parent, info in store.categorygroups.items():
        children = [
            {"name": child, "count": counts.get(child, 0)}
            for child in (info or {}).get("categories") or []
        ]
        entry = {
            "name": parent,
            "slug": (info or {}).get("slug") or "",
            "product_count": sum(c["count"] for c in children),
            "child_count": len(children),
        }
        if detail != "compact":
            entry["children"] = children
        parents.append(entry)
    return store.envelope(notes=False, parents=parents)


@mcp.tool(annotations=READONLY)
async def list_brands(query: str | None = None, limit: int = 50) -> dict:
    """ブランドを検索する（部分一致、またはブランドグループ名／スラッグ。日英表記ゆれは自動で吸収する）。各ブランドの掲載件数つき。"""
    await store.ensure_fresh()
    from .data import alias_variants, nfkc

    counts: dict[str, int] = defaultdict(int)
    groups: dict[str, str] = {}
    for p in store.products:
        if p["brand"]:
            counts[p["brand"]] += 1
            groups[p["brand"]] = p.get("brand_group", "")
    items = [
        {"brand": brand, "count": count, "brand_group": groups.get(brand, "")}
        for brand, count in counts.items()
    ]
    if query:
        targets = alias_variants(query)
        items = [
            i
            for i in items
            if any(
                t in nfkc(i["brand"]) or t in nfkc(i["brand_group"]) for t in targets
            )
        ]
    items.sort(key=lambda i: -i["count"])
    page = items[: max(1, min(limit, 100))]
    return store.envelope(
        notes=False, count=len(page), total_count=len(items), brands=page
    )


@mcp.tool(annotations=READONLY)
async def get_deals(
    category: str | None = None,
    min_savings_percentage: int = 0,
    min_score: int = 70,
    sale_type: str | None = None,
    max_price: int | None = None,
    brand: str | None = None,
    query: str | None = None,
    sort: str = "recommended",
    limit: int = 8,
    offset: int = 0,
) -> dict:
    """現在セール中の商品を返す。

    sort は recommended（既定。スコアを主・割引率を従としたバランス順）/
    savings（割引率順）/ score（スコア順）/ price_asc（安い順）。
    割引率の高い商品には低スコアのものが混ざりやすいため、既定でスコア70点以上に
    絞っている。全件を確認したい場合は min_score=0 を指定すること。
    brand / query / max_price でも絞れる。offset で続きのページを取得できる。

    セールの種類は各商品の deal_badge（例: タイムセール / プライム会員限定セール /
    ブラックフライデー）で区別される。sale_type に種別名の一部（例: ブラック
    フライデー、プライム）を渡すと、そのバッジの商品だけに絞れる。応答の
    available_badges には、sale_type 以外の現在の条件に合う範囲で開催中の
    セール種別と件数が入る（結果が0件のときに、存在しないセール種別が
    件数つきで返ることはない）。

    応答には uninvestigated_results が含まれることがある。これは当サイト
    未調査のセール商品（最大5件、件数は uninvestigated_total）で、バッジは
    取得から24時間以内のものだけを対象にしている。スコアは無く、価格は
    price_as_of 時点の参考価格、出典は各商品の catalog_url。調査済みの
    候補とは分けて提示すること。sale_type / brand / query / max_price /
    min_savings_percentage は未調査分にも適用される（category は未調査分
    には適用されない）。
    """
    await store.ensure_fresh()
    result = store.deals_query(
        category=category,
        min_savings_percentage=min_savings_percentage,
        min_score=min_score,
        sale_type=sale_type,
        max_price=max_price,
        brand=brand,
        query=query,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    await store.ensure_catalog_fresh()
    catalog = store.search_catalog(
        query=query,
        brand=brand,
        max_price=max_price,
        in_stock_only=True,
        limit=5,
        sale_type=sale_type,
        badged_only=True,
        min_savings=min_savings_percentage,
    )
    out = store.envelope(
        notes=bool(result["items"] or catalog["items"]),
        count=len(result["items"]),
        total_count=result["total"],
        has_more=result["has_more"],
        available_badges=result["available_badges"],
        products=[deal_summary(d) for d in result["items"]],
    )
    if catalog["total"]:
        out["uninvestigated_results"] = [
            catalog_summary(r) for r in catalog["items"]
        ]
        out["uninvestigated_total"] = catalog["total"]
        out["uninvestigated_note"] = (
            "uninvestigated_results は当サイト未調査のセール商品です（スコアなし、"
            "バッジは取得から24時間以内のもののみ）。価格は price_as_of 時点の"
            "参考価格で、出典は各商品の catalog_url です。調査済みの候補を優先し、"
            "未調査分はその旨を明示して分けて提示してください。"
        )
    return out


@mcp.tool(annotations=READONLY)
async def get_bargain(
    target_amount: int = 2000,
    min_amount: int = 0,
    category: str | None = None,
    limit: int = 8,
) -> dict:
    """送料無料ライン等の買い合わせ向けに、target_amount 円以下の商品をスコア順に返す。

    「あと800円で送料無料」のような場合は min_amount=800 を指定すると、不足額に
    届かない安すぎる商品を除外して、ラインを確実に超える候補だけを返せる。
    """
    await store.ensure_fresh()
    page = store.search_page(
        category=category,
        min_score=0,
        max_price=target_amount,
        min_price=min_amount or None,
        in_stock_only=True,
        sort="score",
        limit=limit,
    )
    return store.envelope(
        notes=bool(page["items"]),
        count=len(page["items"]),
        total_count=page["total"],
        products=[product_summary(p) for p in page["items"]],
    )


@mcp.tool(annotations=READONLY)
async def get_recommendations(
    category: str | None = None,
    limit: int = 8,
    recipient: str | None = None,
    occasion: str | None = None,
) -> dict:
    """独自スコア90点以上の高評価おすすめ商品を返す。

    recipient / occasion を渡すと、ギフト属性を持つ商品の中からのおすすめになる
    （指定できる値は search_products と同じ）。
    """
    await store.ensure_fresh()
    page = store.search_page(
        category=category,
        min_score=90,
        sort="score",
        limit=limit,
        recipient=recipient,
        occasion=occasion,
    )
    return store.envelope(
        notes=bool(page["items"]),
        count=len(page["items"]),
        total_count=page["total"],
        products=[product_summary(p) for p in page["items"]],
    )


@mcp.custom_route("/", methods=["GET"])
async def root(_: Request) -> PlainTextResponse:
    return PlainTextResponse(
        "amazon-hikaku MCP server. Connect an MCP client to /mcp . "
        "Data: https://www.amazon-hikaku.com/llms.txt"
    )


# NOTE: "/healthz" is intercepted by Google's frontend on Cloud Run and
# never reaches the container, so the health endpoint lives at "/health".
@mcp.custom_route("/health", methods=["GET"])
async def healthz(_: Request) -> JSONResponse:
    # A health probe also warms the core data, so a client that checks
    # /health before connecting does not pay the full cold load later.
    store.start_warmup()
    return JSONResponse(
        {
            "status": "ok",
            "products": len(store.products),
            "deals": len(store.deals),
            "data_stale": store.stale,
            "data_fetched_at": store.fetched_at,
            **store.status(),
        }
    )


# -- abuse guards ---------------------------------------------------------
MAX_BODY_BYTES = 64 * 1024
RATE_LIMIT_PER_MINUTE = 240
MAX_TRACKED_IPS = 4096

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cache-control", b"no-store"),
]


class _BodyTooLargeError(Exception):
    """Raised when a streaming HTTP request body exceeds MAX_BODY_BYTES."""


def _client_ip(scope: dict, headers: dict[bytes, bytes]) -> str:
    """Resolve client IP, preferring the last X-Forwarded-For hop on Cloud Run."""
    xff = headers.get(b"x-forwarded-for")
    if xff:
        try:
            parts = [p.strip() for p in xff.decode("latin1").split(",") if p.strip()]
            if parts:
                return parts[-1]
        except Exception:
            pass
    client = scope.get("client")
    return client[0] if client else "unknown"


@mcp.prompt()
def shopping_consultation(topic: str = "") -> str:
    """買い物相談: 条件を聞き取りながら候補を絞り込むための相談テンプレート。"""
    theme = topic or "（テーマ未指定）"
    return (
        f"買い物相談を始めてください。テーマ: {theme}\n"
        "進め方:\n"
        "1. まず search_products で候補を調べ、結果の facets（ブランド・価格帯・カテゴリ）を確認する。\n"
        "2. 予算・用途・サイズなどの条件が曖昧なら、facets にある実際の選択肢を使って最大3点まで質問する。\n"
        "3. 回答に合わせて再検索し、候補を比較してまとめ、最後に推奨を1つ挙げる。在庫切れや予算超過の候補は find_similar_products で代替を探す。\n"
        "4. 出典として各商品の citation（詳細レポートへのリンク）を必ずそのまま示し、価格はデータ更新時点の参考価格であることを添える。"
    )


@mcp.prompt()
def gift_consultation(recipient: str = "", occasion: str = "", budget: str = "") -> str:
    """プレゼント選び相談: 相手・シーン・予算からギフト候補を絞る相談テンプレート。"""
    who = recipient or "（相手未指定）"
    scene = occasion or "（シーン未指定）"
    limit = budget or "（予算未指定）"
    return (
        f"プレゼント選びの相談を始めてください。相手: {who} / シーン: {scene} / 予算: {limit}\n"
        "進め方:\n"
        "1. 相手・シーン・予算のうち不足しているものがあれば、最大3点まで質問する（予算帯の目安を示すと答えやすい）。\n"
        "2. search_products に recipient（相手）と occasion（シーン）と max_price（予算）を指定して候補を探し、gift_label の付いた商品を優先して紹介する。\n"
        "3. 件数が少ない場合は recipient / occasion を外した通常検索も行い、「ギフト属性つきの候補」と「属性はないが候補になり得るもの」を分けて示す。\n"
        "4. ラッピング・のし・期限までの配送可否はデータに無いため断定せず、確認できない旨を添える。出典として各商品の citation を必ずそのまま示し、score_label と price_label を併記する。"
    )


@mcp.prompt()
def bargain_hunting(occasion: str = "") -> str:
    """セール・買い合わせ相談: 割引とスコアの両方で候補を絞る相談テンプレート。"""
    theme = occasion or "（用途未指定）"
    return (
        f"セール・買い合わせの相談を始めてください。用途: {theme}\n"
        "進め方:\n"
        "1. get_deals でセール商品を確認する（既定でスコア70点以上に絞られている）。\n"
        "2. 送料無料ラインなど目標金額がある場合は get_bargain で買い合わせ候補も調べる。\n"
        "3. 割引率だけでなくスコアも併記し、用途や予算が曖昧なら最大3点まで質問してから絞り込む。\n"
        "4. 出典として各商品の citation（詳細レポートへのリンク）を必ずそのまま示し、価格はデータ更新時点の参考価格であることを添える。"
    )


class GuardMiddleware:
    """Body-size cap + simple per-IP rate limit + security headers."""

    def __init__(self, app):
        self.app = app
        self._hits: dict[str, deque] = defaultdict(deque)

    def _prune_stale_ips(self, cutoff: float) -> None:
        stale_ips = [ip for ip, q in self._hits.items() if not q or q[-1] < cutoff]
        for ip in stale_ips:
            self._hits.pop(ip, None)
        if len(self._hits) >= MAX_TRACKED_IPS:
            oldest_ip = min(
                self._hits,
                key=lambda k: self._hits[k][-1] if self._hits[k] else 0.0,
            )
            self._hits.pop(oldest_ip, None)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if scope.get("path") == "/mcp":
            # Usually initialize: start the core data load now so it
            # overlaps the client's setup round trips. Non-blocking.
            store.start_warmup()

        response_started = False

        async def guarded_send(message):
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
                raw_headers = list(message.get("headers") or [])
                existing = {k.lower() for k, _ in raw_headers}
                for hk, hv in SECURITY_HEADERS:
                    if hk not in existing:
                        raw_headers.append((hk, hv))
                message = {**message, "headers": raw_headers}
            await send(message)

        headers = dict(scope.get("headers") or [])
        length = headers.get(b"content-length")
        if length is not None:
            try:
                if int(length) > MAX_BODY_BYTES:
                    response = JSONResponse({"error": "request too large"}, status_code=413)
                    await response(scope, receive, guarded_send)
                    return
            except ValueError:
                response = JSONResponse({"error": "invalid content-length"}, status_code=400)
                await response(scope, receive, guarded_send)
                return

        now = time.time()
        cutoff = now - 60
        ip = _client_ip(scope, headers)
        if ip not in self._hits and len(self._hits) >= MAX_TRACKED_IPS:
            self._prune_stale_ips(cutoff)
        hits = self._hits[ip]
        while hits and hits[0] < cutoff:
            hits.popleft()
        if len(hits) >= RATE_LIMIT_PER_MINUTE:
            response = JSONResponse(
                {
                    "error": "rate limit",
                    "detail": (
                        f"上限は {RATE_LIMIT_PER_MINUTE} req/min（IP単位）です。"
                        "少し待ってから再試行してください。認証や設定の問題ではありません。"
                    ),
                    "retry_after_seconds": 60,
                },
                status_code=429,
                headers={"Retry-After": "60"},
            )
            await response(scope, receive, guarded_send)
            return
        hits.append(now)

        received_bytes = 0

        async def guarded_receive():
            nonlocal received_bytes
            message = await receive()
            if message.get("type") == "http.request":
                body = message.get("body", b"") or b""
                received_bytes += len(body)
                if received_bytes > MAX_BODY_BYTES:
                    raise _BodyTooLargeError
            return message

        try:
            await self.app(scope, guarded_receive, guarded_send)
        except _BodyTooLargeError:
            if not response_started:
                response = JSONResponse({"error": "request too large"}, status_code=413)
                await response(scope, receive, guarded_send)



def build_app():
    # Core data warm-up starts on the first /mcp request without blocking
    # it, so health checks still answer immediately. The large
    # uninvestigated catalog loads only when a result actually needs it.
    app = mcp.streamable_http_app()
    app.add_middleware(GuardMiddleware)
    return app


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    uvicorn.run(build_app(), host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
