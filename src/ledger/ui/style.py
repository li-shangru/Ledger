"""The dashboard's one stylesheet.

Streamlit draws the controls, so this names its containers by the keys that
``ledger.ui.shell`` gives them, and its widgets by their test ids. Both can move
when Streamlit does; the smoke checks open every page for that reason. The sheet
is text in a module, like the typeface, because the published source holds no
other kind of asset. It loads nothing.

Black and the heavy weight belong to a settled answer, and red to what went wrong
or can't be undone. Everything else is ink on the page.
"""

from __future__ import annotations

from ledger.ui.typeface import font_faces

_ARROW = (
    "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 14 8'%3E"
    "%3Cpath d='M0 0h14L7 8z'/%3E%3C/svg%3E\")"
)

_SHEET = """
.stApp{
  --page:light-dark(#ffffff,#000000); --ink:light-dark(#111111,#f1f1f1);
  --soft:light-dark(#595959,#b8b8b8); --line:light-dark(#d6d6d6,#454545);
  --wrong:light-dark(#b3261e,#ffb4ab);
  --far:light-dark(#111111,#ffffff); --far-ink:light-dark(#ffffff,#111111);
  --far-soft:light-dark(#b8b8b8,#595959);
  --display:"House Display",Charter,"Noto Serif",Cambria,serif;
  --m:72px; --slot:104px; --left:calc((100% + 144px)*5/12 - 124px);
  --edge:max(41.6667%,calc(50% - 120px));
  --text:17px; --text-l:26px; --small:14px; --small-l:20px; --title:28px; --title-l:36px;
  --gap:72px; --room:min(100cqi,1440px)*.5833 - 124px;
  background:var(--page); color:var(--ink);
  font-variant-numeric:lining-nums tabular-nums; font-synthesis:none;
}
@media (width < 1024px){.stApp{--m:40px;--slot:72px;--room:50cqi - 76px;--left:calc((100% + 80px)/2 - 76px);--edge:50%}}
@media (width < 700px){.stApp{--m:24px;--room:100cqi - 48px;--text:19px;--text-l:29px;--small:15px;--small-l:22px;--title:24px;--title-l:31px}}

/* The page: one measured column with its margins, and bands that reach both edges */
[data-testid="stMain"]{container-type:inline-size}
[data-testid="stMainBlockContainer"]{max-width:none;padding:0 0 104px}
[data-testid="stMainBlockContainer"]>[data-testid="stVerticalBlock"]{gap:0}
.st-key-menu,.st-key-title_row,.st-key-page,.st-key-foot{
  max-width:1440px;margin-inline:auto;padding-inline:var(--m);width:100%}
.st-key-page{padding-top:40px}
.st-key-foot{padding-top:var(--gap)}
:is(.st-key-page,.st-key-foot):not(:has(*)){display:none}
[data-testid="stHeader"]{background:none;height:0;min-height:0}
[data-testid="stHeader"] *{color:var(--ink)}
[data-testid="stToolbar"]{position:absolute;inset:8px 8px auto auto;width:auto;height:44px;padding:0}
[data-testid="stDecoration"]{display:none}
.stApp p,.stApp li{text-wrap:pretty}
[data-testid="stMarkdownContainer"] :is(p,li),.stHtml{font-size:var(--text);line-height:var(--text-l)}
[data-testid="stCaptionContainer"],[data-testid="stCaptionContainer"] :is(p,li),.note{
  font-size:var(--small)!important;line-height:var(--small-l)!important;color:var(--soft)!important;opacity:1}
.stApp :is(h1,h2,h3,p,ul,dl,dd){font-synthesis:none}
.stHtml :is(h1,h2,h3,p,ul,dl,dd,dt){margin:0;padding:0;text-indent:0;font-weight:400;letter-spacing:0}
.stHtml p:not([class]){font-size:inherit;line-height:inherit}
.stHtml ul{list-style:none}.stHtml li{margin:0;padding:0;font-size:inherit}
.stApp :focus-visible{outline:2px solid currentColor;outline-offset:3px;box-shadow:none}
.hide{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}

/* Headings: a page's title is set in the display face, a part's name is text */
.stApp h1,.st-key-head h1{font-family:var(--display);font-size:var(--title);line-height:var(--title-l);
  font-weight:400;letter-spacing:-.008em;padding:0;margin:0;font-variant-numeric:lining-nums proportional-nums}
.stApp h2,.stApp h3{font-family:inherit;font-size:var(--text);line-height:var(--text-l);font-weight:400;
  letter-spacing:0;padding:0;margin:0}
[data-testid="stHeadingWithActionElements"] :is(h2,h3){padding-top:var(--s4,40px)}
.stApp h4,.stApp h5,.stApp h6{font-size:var(--text);line-height:var(--text-l);font-weight:400;padding:16px 0 0}
[data-testid="stHeaderActionElements"]{display:none}
[data-testid="stMarkdownContainer"] :is(strong,b){font-weight:400}

/* Links, and what stands in for one */
.stApp a:not([data-testid="stBaseLinkButton-primary"],[data-testid="stBaseLinkButton-secondary"]),
.stApp a [data-testid="stMarkdownContainer"]{color:inherit}
[data-testid="stPageLink-NavLink"]{background:none!important;padding:0;gap:0;min-height:0;border-radius:0;display:inline-block;max-width:100%}
[data-testid="stPageLink-NavLink"] [data-testid="stIconMaterial"],
[data-testid="stPageLink-NavLink"]>span:first-child:not(:last-child){display:none}
[data-testid="stPageLink-NavLink"] :is(p,span){white-space:normal;overflow:visible;font-weight:400}
[data-testid="stPageLink-NavLink"] p,.stApp button[kind="tertiary"] p{
  text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:.2em}
[data-testid="stPageLink-NavLink"]:hover p,.stApp button[kind="tertiary"]:hover p{text-decoration-thickness:2px}

/* Menu */
.st-key-menu{display:grid;grid-template-columns:var(--left) minmax(0,1fr);column-gap:var(--slot);
  align-items:baseline;padding-top:40px;padding-bottom:40px}
.st-key-menu>:nth-child(n+2){grid-column:2}
.wordmark{font-size:var(--text);line-height:var(--text-l)}
.st-key-menu_words,.st-key-menu_pages{flex-wrap:wrap;column-gap:32px;row-gap:16px}
:is(.st-key-menu_words,.st-key-menu_pages) :is([data-testid="stLayoutWrapper"],[data-testid="stElementContainer"],[data-testid="stVerticalBlock"]){width:auto;flex:none;min-width:0}
[class*="st-key-menu_"] [data-testid="stPageLink-NavLink"] p{font-size:var(--text);line-height:var(--text-l);text-decoration:none}
[class*="st-key-menu_"] [data-testid="stPageLink-NavLink"]:hover p,
[class*="st-key-menu_here"] [data-testid="stPageLink-NavLink"] p{text-decoration:underline;text-decoration-thickness:1px}
.st-key-menu_pages{padding-top:12px;column-gap:20px;row-gap:12px}
.st-key-menu_pages [data-testid="stPageLink-NavLink"] p{font-size:var(--small);line-height:var(--small-l);color:var(--soft)}
.st-key-menu_pages [class*="st-key-menu_here"] p{color:var(--ink)}
@media (width < 1024px){.st-key-menu_words{column-gap:20px}}
@media (width < 700px){
.st-key-menu{display:flex;padding-block:24px 32px}
.st-key-menu>*+*{margin-top:12px}
.st-key-menu_words{row-gap:12px}.st-key-menu_pages{padding-top:4px}}

/* The band. The question and its working stand on the page, the answer on the black.
   Nothing settled yet: no black. */
.st-key-answered{border-block:1px solid var(--line);width:100%;
  padding-inline:max(var(--m),calc((100cqi - 1440px)/2 + var(--m)));padding-block:40px;
  display:grid;grid-template-columns:var(--left) var(--slot) minmax(0,1fr);align-items:last baseline;align-content:start}
/* One rule paints the black and names the colors that may stand on it. Without it both
   are gone, and what they would have colored falls back to ink on the page. */
.st-key-answered:has(.settled){--behind:var(--far);--on:var(--far-ink);--on-soft:var(--far-soft);
  background:linear-gradient(90deg,var(--page) var(--edge),var(--behind) var(--edge))}
.st-key-answered>[data-testid="stLayoutWrapper"]:has(>.st-key-ask){grid-area:1/1;margin-bottom:24px;min-width:0}
:is(.st-key-answered>[data-testid="stLayoutWrapper"]:has(>.st-key-answer)),
.st-key-answered .st-key-answer,.st-key-answered .st-key-answer>[data-testid="stElementContainer"]:has(.sum-band),
.st-key-answered .stHtml:has(>.sum-band),.sum-band,.sum-band>.far{display:contents}
.st-key-ask{max-width:416px}
.st-key-choose{padding-bottom:16px}
.stHtml .stands-for{padding-top:4px}
.st-key-fields:has(.st-key-subject [data-testid]){display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.from{grid-area:2/1;display:table;justify-self:start;font-size:var(--text);line-height:var(--text-l)}
.from li{display:table-row}.from li>*{display:table-cell}
.from li>:first-child{text-align:end;padding-inline-end:16px;white-space:nowrap}
.from.words li>:first-child{display:none}
.big,.is{font-family:var(--display);font-size:min(calc(min(100cqi,1440px)*.0625),calc((var(--room))/var(--wide,5)));line-height:1.02;letter-spacing:-.02em;
  font-variant-numeric:lining-nums proportional-nums}
.stHtml .big{grid-area:2/3;white-space:nowrap;letter-spacing:-.02em}
.stHtml .settled :is(.big,.is),.stHtml .settled .big{font-weight:600}
.settled .big{color:var(--on,var(--ink))}
.is{grid-area:2/2;position:relative;text-align:center;letter-spacing:0;color:var(--ink)}
.is .half{display:block;position:absolute;inset-block:0;inset-inline-end:0;width:50%;overflow:hidden;color:var(--on,var(--ink))}
.is .half>span{display:block;width:200%;margin-inline-start:-100%;text-align:center}
.then{grid-area:3/3;margin-top:16px;max-width:640px}
.then.level{grid-row:2;margin:0;max-width:640px}
.settled .then .note{color:var(--on-soft,var(--soft))!important}
.then .title,.title{font-family:var(--display);font-size:var(--title);line-height:var(--title-l);letter-spacing:-.008em}
.st-key-answer>[data-testid="stLayoutWrapper"]:has(>.st-key-act){grid-area:4/3;margin-top:24px}
.st-key-answered:has(.settled) .st-key-act{color:var(--on-soft)}
.st-key-act{align-items:start}
.st-key-answered:not(:has(.settled)) .st-key-act [data-testid="stPageLink-NavLink"]{
  background:var(--ink)!important;padding:8px 23px;min-height:44px;border:1px solid transparent}
.st-key-answered:not(:has(.settled)) .st-key-act [data-testid="stPageLink-NavLink"] :is(p,span){color:var(--page)!important;text-decoration:none}
.st-key-answered:not(:has(.settled)) .st-key-act [data-testid="stPageLink-NavLink"]:hover p{text-decoration:underline}
.st-key-page:has(.st-key-answered){padding:0;max-width:none}
.st-key-title_row:not(:has(h1,[data-testid="stSelectbox"])){display:none}
.st-key-answered:has(.settled) [data-testid="stLayoutWrapper"]:has(>.st-key-act){margin-top:0}
.st-key-answered:has(.settled) .st-key-act :is(p,button){color:var(--on-soft);font-size:var(--small);line-height:var(--small-l)}
@media (width < 700px){
.st-key-answered,.st-key-answered:has(.settled){display:flex;align-items:stretch;background:none;border:0;padding-block:16px 0}
.st-key-answered>[data-testid="stLayoutWrapper"]:has(>.st-key-ask){margin-bottom:16px}
.st-key-ask{max-width:none}
.st-key-answered .from{align-self:flex-start}
.st-key-fields:has(.st-key-subject [data-testid]){display:flex}
.is{display:none}
.stHtml .big{display:block;font-size:min(56px,16cqi,calc((var(--room))/var(--wide,5)))}
.sum-band>.far{display:block;margin-top:40px}
.then,.then.level{margin-top:12px}
.settled>.far{background:var(--behind,none);margin:40px calc(var(--m)*-1) 0;padding:24px var(--m) 28px}
.st-key-answered:has(.settled) [data-testid="stLayoutWrapper"]:has(>.st-key-act){background:var(--behind);margin:-16px calc(var(--m)*-1) 0;width:calc(100% + 2*var(--m));max-width:none;padding:0 var(--m) 28px}
}

/* Rows: a hairline, a name on the left and what is said about it on the right */
[class*="st-key-row_"]{display:grid;grid-template-columns:var(--left) minmax(0,1fr);column-gap:var(--slot);
  align-items:baseline;border-top:1px solid var(--line);padding:16px 0 24px}
[class*="st-key-said_"]{max-width:640px;gap:16px}
.st-key-row_more>:last-child [class*="st-key-said_"]{max-width:none}
[class*="st-key-inline_"],[class*="st-key-inline_"] *{display:inline!important;line-height:var(--text-l)}
[class*="st-key-inline_"] [data-testid="stIconMaterial"],
[class*="st-key-inline_"] [data-testid="stPageLink-NavLink"]>span:first-child:not(:last-child){display:none!important}
[class*="st-key-links_"]{column-gap:24px;row-gap:16px;flex-wrap:wrap}
[class*="st-key-section_"],.st-key-months{padding-top:var(--gap)}
.st-key-page>:first-child>:is(.st-key-months,[class*="st-key-section_"]){padding-top:0}
.st-key-section_opened{gap:24px;border-top:1px solid var(--ink);padding-top:16px;margin-top:24px}
@media (width < 700px){
[class*="st-key-row_"]{display:flex}
[class*="st-key-row_"]>*+*{margin-top:8px}
[class*="st-key-row_"]>:first-child h2{color:var(--soft)}}

/* Amounts: a name, a bar from zero, an exact amount */
[class*="st-key-amount_"]{display:grid;grid-template-columns:var(--left) var(--slot) minmax(0,1fr) 15%;
  align-items:baseline;border-top:1px solid var(--line);padding:8px 0 7px}
.table-head,.table-foot{display:grid;grid-template-columns:var(--left) var(--slot) minmax(0,1fr) 15%;align-items:baseline}
.table-head{padding-bottom:7px;font-size:var(--small);line-height:var(--small-l);color:var(--soft)}
.table-foot{border-top:1px solid var(--ink);padding:8px 0 7px}
.table-foot.thin{border-top-color:var(--line)}
.table-head.plain+.table-foot{border-top-color:var(--ink)}
.st-key-near_where,.st-key-near_months{padding-top:40px}
.stHtml :is(.table-foot b){font-weight:600}
[class*="st-key-amount_"]>:first-child{grid-column:1}
[class*="st-key-amount_"]>:last-child,[class*="st-key-amount_"] .stHtml,.bar-row{display:contents}
.track{grid-column:3;padding-inline-end:24px}.table-head:not(.spans,.plain)>:nth-child(2){grid-column:3}
.n{text-align:end;white-space:nowrap}
:is(.bar-row,.table-head,.table-foot)>.n{grid-column:4}
.bar{display:block;height:14px;min-width:2px;background:var(--ink);forced-color-adjust:none}
@media (width < 700px){
[class*="st-key-amount_"]{grid-template-columns:minmax(0,1fr) auto;padding-bottom:12px;column-gap:16px}
.table-head:not(.spans),.table-foot:not(.spans){grid-template-columns:minmax(0,1fr) auto}
.table-head:not(.spans,.plain)>:nth-child(2){display:none}
.track{grid-area:2/1/3/3;padding:6px 0 0}.bar{height:12px}
:is(.bar-row,.table-head:not(.spans),.table-foot:not(.spans))>.n{grid-column:2}}

/* Amounts by month */
[class*="st-key-months_"],.spans{display:grid;grid-template-columns:var(--left) minmax(0,1fr);column-gap:var(--slot);align-items:baseline}
[class*="st-key-months_"]{border-top:1px solid var(--line);padding:8px 0 10px}
[class*="st-key-months_"]>:last-child,[class*="st-key-months_"] .stHtml{display:contents}
.st-key-near_where .st-key-amount_0,.st-key-near_months .st-key-months_0{border-top-color:var(--ink)}
.cells{display:grid;grid-template-columns:repeat(var(--n),minmax(0,1fr));column-gap:24px;grid-column:2}
.under{grid-column:1/-1;width:calc((100% + 144px)*5/12 - 84px);padding-top:6px}.under .bar{height:12px}
.cells .h{display:none}
.table-head.spans .n{white-space:normal}
/* Amounts too wide to stand side by side keep the right column, one under another */
.st-key-near_months:has(.widest) .table-head.spans{display:none}
.st-key-near_months:has(.widest) .cells{display:block}
.st-key-near_months:has(.widest) .cells>*{display:flex;justify-content:space-between}
.st-key-near_months:has(.widest) .cells .h{display:inline;color:var(--soft)}
@container (width < 1420px){
.st-key-near_months:has(.wide) .table-head.spans{display:none}
.st-key-near_months:has(.wide) .cells{display:block}
.st-key-near_months:has(.wide) .cells>*{display:flex;justify-content:space-between}
.st-key-near_months:has(.wide) .cells .h{display:inline;color:var(--soft)}}
@container (width < 1024px){.cells{column-gap:16px;margin-inline-start:calc(var(--slot)*-1)}}
@container (width < 1100px){
.st-key-near_months:has(.many) .table-head.spans{display:none}
.st-key-near_months:has(.many) [class*="st-key-months_"],.st-key-near_months:has(.many) .table-foot.spans{display:block;padding-block:12px}
.st-key-near_months:has(.many) [class*="st-key-months_"]>:last-child{display:flex;flex-direction:column}
.st-key-near_months:has(.many) .cells{display:block;margin:0}
.st-key-near_months:has(.many) .cells>*{display:flex;justify-content:space-between}
.st-key-near_months:has(.many) .cells .h{display:inline;color:var(--soft)}
.st-key-near_months:has(.many) .under{width:auto;padding-block:6px 8px;order:-1}}
@container (width < 672px){
.st-key-near_months .table-head.spans{display:none}
.st-key-near_months [class*="st-key-months_"],.st-key-near_months .table-foot.spans{display:block;padding-block:12px}
.st-key-near_months [class*="st-key-months_"]>:last-child{display:flex;flex-direction:column}
.st-key-near_months .cells{display:block;margin:0}
.st-key-near_months .cells>*{display:flex;justify-content:space-between}
.st-key-near_months .cells .h{display:inline;color:var(--soft)}
.st-key-near_months .under{width:auto;padding-block:6px 8px;order:-1}}

/* Facts nobody decides by: small, side by side */
.stHtml .facts{display:grid;--c:calc((var(--left) + var(--slot))/2 - 40px);grid-template-columns:var(--c) var(--c) minmax(0,1fr) minmax(0,1fr);
  gap:24px 40px;font-size:var(--small);line-height:var(--small-l);border-top:1px solid var(--line);padding-top:16px}
.facts dt{color:var(--soft)}
@media (width < 1024px){.stHtml .facts{grid-template-columns:var(--left) minmax(0,1fr);column-gap:var(--slot)}}
.st-key-foot_row{display:grid;grid-template-columns:var(--left) minmax(0,1fr);column-gap:var(--slot);align-items:end;
  border-top:1px solid var(--line);padding-top:16px}
.st-key-foot_row [data-testid="stTextInput"]{max-width:416px}
.st-key-foot .stHtml{font-size:var(--small);line-height:var(--small-l);color:var(--soft)}
@media (width < 700px){.st-key-foot_row{display:flex;gap:16px}}

/* The other pages: title and period on one line, then the page */
.st-key-title_row{display:grid;grid-template-columns:var(--left) minmax(0,1fr);column-gap:var(--slot);align-items:start;
  border-top:1px solid var(--line);padding-top:40px}
.st-key-title_row>:nth-child(2){grid-column:2}
.st-key-title_row .st-key-period{max-width:416px}
.st-key-head .status{padding-top:4px}
.st-key-head:not(:has(*)){display:none}
@media (width < 1024px){.st-key-title_row{display:flex}.st-key-title_row>*+*{margin-top:24px}}

/* The compact figures the other pages open with */
.ledger-status-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(200px,100%),1fr));gap:24px 40px}
.ledger-status-cell,[data-testid="stMetric"]{border:0;border-top:1px solid var(--line);border-radius:0;background:none;padding:12px 0 0;min-width:0}
.ledger-status-label,[data-testid="stMetricLabel"],[data-testid="stMetricLabel"] *{
  font-size:var(--small)!important;line-height:var(--small-l);color:var(--soft);white-space:normal!important;overflow:visible!important}
.ledger-status-value{font-size:var(--text);line-height:var(--text-l);overflow-wrap:anywhere}
.is-primary .ledger-status-value,[data-testid="stMetricValue"],[data-testid="stMetricValue"] *{
  font-family:var(--display);font-size:var(--title)!important;line-height:var(--title-l);font-weight:400;
  letter-spacing:-.008em;white-space:normal!important;overflow:visible!important;overflow-wrap:anywhere}
.ledger-status-detail{font-size:var(--small);line-height:var(--small-l);color:var(--soft);overflow-wrap:anywhere}
[data-testid="stMetricDelta"],[data-testid="stMetricDelta"] *{color:var(--soft)!important;background:none!important;font-size:var(--small)}
[data-testid="stMetricDelta"]{padding:0!important}

/* Buttons: one solid, the rest outlined, and words that act */
.stApp button:is([kind^="primary"],[kind^="secondary"]),[data-testid^="stBaseLinkButton"]{
  min-height:44px;padding:8px 23px;border:1px solid var(--ink);border-radius:0;box-shadow:none;font-weight:400}
.stApp button[kind^="primary"]{background:var(--ink)!important;color:var(--page)!important}
.stApp button[kind^="secondary"]{background:var(--page)!important;color:var(--ink)!important}
.stApp button:is([kind^="primary"],[kind^="secondary"]):hover p{text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:.2em}
.stApp button:is([kind^="primary"],[kind^="secondary"]):disabled{background:var(--page)!important;color:var(--soft)!important;border-color:var(--line);cursor:default}
.stApp button:is([kind^="primary"],[kind^="secondary"]):disabled p{text-decoration:none!important}
.stApp button[kind="tertiary"]{min-height:0;padding:0;border:0;background:none!important;color:inherit;text-align:start;font-weight:400;box-shadow:none}
.stApp button p{font-size:var(--text);line-height:var(--text-l)}
.stApp button:is([kind^="primary"],[kind^="secondary"],[kind="tertiary"]){font-size:var(--text)}
@media (pointer:coarse){.stApp button[kind="tertiary"],[data-testid="stPageLink-NavLink"]{padding-block:8px;margin-block:-8px}}

/* Choose one */
[data-testid="stButtonGroup"] [role]{flex-wrap:wrap!important;overflow:visible!important;-webkit-mask:none!important;mask:none!important}
[data-testid="stButtonGroup"] button{min-height:44px;padding:8px 19px 9px;border:1px solid var(--ink)!important;border-radius:0!important;
  background:var(--page)!important;color:var(--ink)!important;box-shadow:none;font-size:var(--text)}
[data-testid="stButtonGroup"] button:is([kind$="Active"],[aria-checked="true"],[aria-pressed="true"]){background:var(--ink)!important;color:var(--page)!important}
[data-testid="stButtonGroup"] button p{color:inherit;font-size:var(--text)}
[data-testid="stTabs"] [role="tablist"]{gap:24px;border-bottom:1px solid var(--line)}
[data-testid="stTabs"] [role="tab"]{padding:0 0 8px;color:var(--soft);background:none}
[data-testid="stTabs"] [role="tab"] p{font-size:var(--text);line-height:var(--text-l)}
[data-testid="stTabs"] [role="tab"][aria-selected="true"]{color:var(--ink)}

/* Fields */
[data-testid="stWidgetLabel"]{min-height:0;margin-bottom:8px}
[data-testid="stWidgetLabel"] p{font-size:var(--small)!important;line-height:var(--small-l)!important;color:var(--soft)}
:is([data-testid="stCheckbox"],[data-testid="stRadio"]) [data-testid="stWidgetLabel"] p{font-size:var(--text)!important;line-height:var(--text-l)!important;color:var(--ink)}
.stApp :is(.react-aria-ComboBox [role="group"],[data-testid="stTextInputRootElement"],[data-testid="stNumberInputContainer"],
[data-testid="stTextAreaRootElement"],[data-testid="stDateInputField"]){
  min-height:44px;border:1px solid var(--ink);border-radius:0;background:var(--page);box-shadow:none}
.stApp :is(.react-aria-ComboBox [role="group"],[data-testid="stTextInputRootElement"],[data-testid="stNumberInputContainer"],
[data-testid="stTextAreaRootElement"]):focus-within{outline:2px solid var(--ink);outline-offset:2px}
.stApp :is(input,textarea){font-size:var(--text)}
.stApp :is(.react-aria-ComboBox [role="group"],[data-testid="stTextInputRootElement"],[data-testid="stNumberInputContainer"],
[data-testid="stTextAreaRootElement"]) :is(input,textarea,button){outline:0!important;border:0;box-shadow:none;background:none}
[data-testid="stDateInputField"]{font-size:var(--text)}
.react-aria-ComboBox input{padding-inline-start:15px}
[data-testid="stSelectbox"] .react-aria-ComboBox button svg{visibility:hidden}
[data-testid="stSelectbox"] .react-aria-ComboBox button{position:relative;min-width:44px}
[data-testid="stSelectbox"] .react-aria-ComboBox button::after{content:"";position:absolute;inset-inline-end:16px;top:calc(50% - 4px);
  width:13px;height:8px;background:var(--ink);-webkit-mask:ARROW center/contain no-repeat;mask:ARROW center/contain no-repeat;pointer-events:none}
[data-testid="stSliderThumbValue"] p,[data-testid="stSliderTickBar"] p{white-space:nowrap!important;word-break:normal!important;overflow-wrap:normal!important}
[data-testid="InputInstructions"]{color:var(--soft)!important;font-size:12px}

/* What is said in passing: two hairlines, no color. What went wrong keeps its red */
[data-testid="stAlert"]>div,[data-testid="stAlertContainer"]{background:none!important;color:var(--ink)!important;border-radius:0;
  border:0;border-block:1px solid var(--line);padding:16px 0}
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]){color:var(--wrong)!important;border-color:var(--wrong)}
[data-testid="stAlertContainer"] [data-testid="stAlertDynamicIcon"]{display:none}
[data-testid="stExpander"] details{border:0!important;border-top:1px solid var(--line)!important;border-radius:0}
[data-testid="stExpander"] summary{border:0!important;padding:12px 0;color:var(--ink)}
[data-testid="stExpander"] summary:hover{color:var(--ink);text-decoration:underline}
[data-testid="stExpanderDetails"]{padding:8px 0 24px}
[data-testid="stForm"]{border:0;border-top:1px solid var(--line);border-radius:0;padding:24px 0 0}
[data-testid="stFileUploaderDropzone"]{background:none;border:1px solid var(--ink);border-radius:0}
[data-testid="stDataFrame"]>div,[data-testid="stDataFrameResizable"]{border-radius:0;border-color:var(--line)!important}
[data-testid="stProgress"] [role="progressbar"]>div>div{border-radius:0}
.stApp :is(code,pre){font-size:.86em;border-radius:0}
.stApp hr{margin:16px 0;border-color:var(--line)}
@media (width < 700px){
.stApp :is(code,[data-testid="stCode"] pre){white-space:pre-wrap!important;overflow-wrap:anywhere}
[data-testid="stJson"]{overflow-wrap:anywhere}
.stApp button:is([kind^="primary"],[kind^="secondary"]){width:100%}}
@media print{.st-key-menu,.st-key-foot,[data-testid="stHeader"]{display:none}
.st-key-answered{background:none!important}.settled :is(.big,.then,.note){color:#000!important}.is .half{display:none}}
"""


def stylesheet() -> str:
    return font_faces() + _SHEET.replace("ARROW", _ARROW)


__all__ = ["stylesheet"]
