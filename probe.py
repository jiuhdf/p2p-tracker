import requests, json
H={"User-Agent":"Mozilla/5.0","Content-Type":"application/json"}
d=requests.post("https://api2.bybit.com/fiat/otc/configuration/queryAllPaymentList",json={},headers=H,timeout=30).json()["result"]
print("RKEYS",list(d.keys()))
m=json.loads(d["currencyPaymentIdMap"]); ngn=[str(x) for x in m["NGN"]]; print("NGN_IDS",ngn)
for k,v in d.items():
    if k=="currencyPaymentIdMap": continue
    if isinstance(v,list):
        for e in v:
            if str(e.get("id") or e.get("paymentType")) in ngn: print("PM",json.dumps(e)[:300])
    else: print("OTHER",k,str(v)[:200])
