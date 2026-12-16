import json
from urllib.parse import urljoin
from selectolax.parser import HTMLParser
from lxml import etree
from models import Candidate, normalize_url, is_media

def valid_link(base, value):
    if not value:
        return None
    try:
        return normalize_url(urljoin(base, value.strip()))
    except (ValueError, UnicodeError):
        return None

def extract_html(html, page_url):
    tree = HTMLParser(html)
    node = tree.css_first('title')
    title = (node.text().strip()[:300] if node else '') or 'Untitled video'
    media, links = {}, set()
    def add(value):
        url = valid_link(page_url, value)
        if url and is_media(url):
            media[url] = Candidate(url,page_url,title)
    for node in tree.css('video, video source'):
        add(node.attributes.get('src'))
        add(node.attributes.get('data-src'))
    for node in tree.css('a[href]'):
        url = valid_link(page_url,node.attributes.get('href'))
        if url:
            if is_media(url): add(url)
            else: links.add(url)
    for node in tree.css('meta[property]'):
        if node.attributes.get('property') in {'og:video','og:video:url','og:video:secure_url'}:
            add(node.attributes.get('content'))
    def walk(value, depth=0):
        if depth > 20: return
        if isinstance(value,list):
            for item in value: walk(item,depth+1)
        elif isinstance(value,dict):
            types = value.get('@type', [])
            if isinstance(types,str): types = [types]
            if isinstance(types,list) and 'VideoObject' in types and isinstance(value.get('contentUrl'),str):
                add(value['contentUrl'])
            for item in value.values():
                if isinstance(item,(dict,list)): walk(item,depth+1)
    for node in tree.css('script[type="application/ld+json"]'):
        try: walk(json.loads(node.text()))
        except (ValueError,TypeError,RecursionError): pass
    return list(media.values()),sorted(links)

def extract_sitemap(data):
    parser = etree.XMLParser(resolve_entities=False,no_network=True,load_dtd=False,huge_tree=False)
    root = etree.fromstring(data,parser=parser)
    return [x.strip() for x in root.xpath("//*[local-name()='loc']/text()") if x.strip()]
