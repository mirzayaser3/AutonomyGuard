"""Generate a standalone, offline console for a synthetic 300-cluster walkthrough."""
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "charts/autonomyguard-console/app"

FIXTURE = """
window.consoleFixture = (() => {
  const regions = ["eu-central","eu-west","us-east","us-west","ap-south","ap-east"];
  const domains = ["storefront","payments","identity","orders","delivery"];
  const names = ["checkout-api","pricing","token-service","order-api","shipment-tracker",
    "product-catalog","payment-quotes","sessions","order-events","address-book",
    "offers","refunds","access-rules","invoices","dispatch"];
  const kinds = ["Deployment","Deployment","StatefulSet","Service","DaemonSet"];
  const stamp = Math.floor(Date.now()/1000);
  const hex = n => n.toString(16).padStart(32,"0");
  const sites = Array.from({length:300},(_,i) => ({
    name:regions[Math.floor(i/50)]+"-"+(i%5===4?"prod":"stage")+"-"+String(i%50+1).padStart(2,"0"),
    id:hex(1000+i), at:stamp, error:"",
    rows:Array.from({length:500},(_,j) => {
      const n = i*500+j;
      const name = names[j] || "worker-"+String(j).padStart(3,"0");
      return [domains[j%5],kinds[j%5],name,hex(n+1),
        n%97===1?"degraded":n%277===7?"unknown":"ready"];
    })
  }));
  return {version:1,started:stamp,sites};
})();
"""


def build(dest):
    html = (APP / "index.html").read_text()
    html = html.replace('<link rel="stylesheet" href="/console.css">',
                        "<style>" + (APP / "console.css").read_text() + "</style>")
    html = html.replace('<script defer src="/console.js"></script>', "")
    html = html.replace("</body>", "<script>" + FIXTURE + (APP / "console.js").read_text()
                        + "</script></body>")
    with dest.open("x", encoding="utf-8") as f:
        f.write(html)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
