import requests, json
H={"User-Agent":"Mozilla/5.0","Content-Type":"application/json"}
r=requests.post("https://api2.bybit.com/fiat/otc/item/online",json={"tokenId":"USDT","currencyId":"NGN","payment":[],"side":"1","size":"5","page":"1","amount":"200000"},headers=H,timeout=30)
it=r.json()["result"]["items"]
print("KEYS",sorted(it[0].keys()))
for i in it[:5]: print({k:i[k] for k in i if "ayment" in k or k in("price","nickName")})
for url,body in [("https://api2.bybit.com/fiat/otc/configuration/queryAllPaymentList",{}),("https://api2.bybit.com/fiat/otc/configuration/queryAllPaymentList",None)]:
    try:
        rr=requests.post(url,json=body,headers=H,timeout=30) if body is not None else requests.get(url,headers=H,timeout=30)
        d=rr.json(); print("PAYLIST",rr.status_code, json.dumps(d)[:3000]); break
    except Exception as e: print("ERR",type(e).__name__)
