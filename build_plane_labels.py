"""Refresh offline labels with an FAA CNT chapter 3 section 3 HTML table
and Natural Earth's ne_50m_admin_0_countries.geojson as positional arguments."""
import gzip, html, json, re, sys
from pathlib import Path

def operators(page):
    result={}
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>",page,re.I|re.S):
        fields=[" ".join(html.unescape(re.sub("<[^>]*>","",s)).split())
                for s in re.findall(r"<td\b[^>]*>(.*?)</td>",row,re.I|re.S)]
        if len(fields)!=4:continue
        code,_,_,spoken=fields
        if re.fullmatch("[A-Z]{3}",code) and re.fullmatch("[A-Z][A-Z -]{1,39}",spoken):
            result[code]=spoken
    if result.get("BAW")!="SPEEDBIRD" or result.get("QTR")!="QATARI" or len(result)<5000:
        raise ValueError("Check identifier table format")
    return result

def countries(features):
    result=[]
    for entry in features:
        p=entry["properties"]
        name=p.get("NAME_EN") or p["NAME"]
        if name=="United States of America":name="United States"
        if not name or not -85<=p["LABEL_Y"]<=85 or not -180<=p["LABEL_X"]<=180:continue
        result.append([name,round(p["LABEL_Y"],4),round(p["LABEL_X"],4),p["MIN_LABEL"],p["LABELRANK"]])
    if len(result)<200:raise ValueError("Missing country labels")
    return sorted(result,key=lambda row:(row[3],row[4],row[0]))

if __name__=="__main__":
    target=Path("plane.json.gz")
    with gzip.open(target) as file:data=json.load(file)
    data["operators"]=operators(Path(sys.argv[1]).read_text(encoding="utf8"))
    data["countries"]=countries(json.loads(Path(sys.argv[2]).read_bytes())["features"])
    print(len(data["operators"]),"radio names,",len(data["countries"]),"map labels")
    target.write_bytes(gzip.compress(json.dumps(data,separators=(",",":")).encode(),mtime=0))
