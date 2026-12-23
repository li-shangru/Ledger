"""Ledger's icon for the dashboard's browser tab.

The drawing is kept as text because source exports admit no image files outside
docs/images. Streamlit turns an SVG string into a data URI, so nothing is fetched.
"""

TAB_ICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120" role="img" aria-label="A receipt. The total stands out.">'
    '<clipPath id="t">'
    '<rect width="120" height="120" rx="27"/>'
    "</clipPath>"
    '<rect width="120" height="120" rx="27" fill="#111111"/>'
    '<path d="M24.4 -9V103l17.8 -19 17.8 19 17.8 -19 17.8 19V-9" clip-path="url(#t)" fill="none" stroke="#f9ba52" stroke-width="11.25" stroke-linejoin="round"/>'
    '<rect x="41.25" y="37.5" width="37.5" height="22.5" rx="1.6" fill="#ffffff"/>'
    "</svg>"
)
