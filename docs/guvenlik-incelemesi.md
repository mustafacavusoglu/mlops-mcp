# mlops-mcp Güvenlik İncelemesi

Bağımsız, saldırgan bir güvenlik testi. Yazarın "read-only olacak, bu kesin" +
"güvenlik" + banka/KVKK bağlamındaki gereksinimlerine karşı canlı test bedi
(3 kind cluster, LiteLLM) üzerinde denendi ve upstream kaynak
(`containers/kubernetes-mcp-server` v0.2.0, `/tmp/kmcp/src`) okunarak doğrulandı.

Her bulgu için "canlı doğrulandı" mı yoksa "kaynaktan/akıl yürütmeyle" mi
olduğu işaretlidir. Test ortamı: contexts `kind-ocp-prod/uat/dev`, direkt uçlar
`https://localhost:18441-18443/mcp`, `test/.work/*.reader.token` (gerçek LiteLLM
kimliği) ve `*.admin.token` (yalnızca test amaçlı cluster-admin).

## Düzeltme durumu (inceleme sonrası)

Bu rapor ilk sürüme karşı yazıldı. Bulgular şöyle ele alındı. Düzeltilmiş sürümde `test/e2e.py` 203 kontrolün tamamını geçti; model ile uçtan uca deneme bu sayıya dahil.

| # | Önem | Durum | Ne yapıldı |
|---|------|-------|------------|
| 1 | HIGH | **Düzeltildi** | `view` bağlaması kaldırıldı. Yerine açık listeli `<NAME>-<NAMESPACE>-reader` ClusterRole kondu: yalnız get/list/watch, Route ve BuildConfig içermez. Ayrıca `EXTRA_DENIED_RESOURCES` varsayılanı Route ve BuildConfig'i sunucuda da engeller. |
| 2 | HIGH | **Düzeltildi** | ConfigMap rolde yok ve varsayılan olarak `denied_resources` ile engelleniyor. Canlı doğrulandı: `can-i get/list configmaps = no`, `resources_get ConfigMap` reddedildi (reader ve cluster-admin token'larıyla). |
| 3 | MEDIUM | **Düzeltildi** | Yanıltıcı `[http] rate_limit_*` ayarı ve parametreleri kaldırıldı. Hız sınırı Route'a taşındı (`rate-limit-connections`, `ROUTE_RATE_HTTP`). LiteLLM anahtarlarına `rpm_limit` verilmesi README'de öneriliyor. `max_in_flight` (64) eşzamanlılığı sınırlamaya devam ediyor. |
| 4 | MEDIUM | **Belgelendi** | README "Token" bölümü süreli token'ı öneriyor (`oc create token --duration`) ve yenileme ile iptal adımlarını veriyor. Süreli token'ın bitiş zamanını Kubernetes API sunucusu doğrular; sunucunun yerelde JWT doğrulamaması bunu değiştirmez. |
| 5 | MEDIUM | **Seçenek** | `pods_log` MLOps hata ayıklaması için açık bırakıldı. KVKK riski README'de anlatılıyor; tek satırla kapatılabilir (`DISABLED_TOOLS` içine `"pods_log"`). |
| 6 | MEDIUM | **Kabul / belgelendi** | Pod ve Deployment tanımını okuyabilen herkes düz yazılmış env değerlerini de görür. Çözüm, uygulamaların `secretKeyRef` kullanmasıdır (README). |
| 7 | LOW | **Kabul** | 9090 Service'te yok, NetworkPolicy bu porta giriş vermiyor. |
| 8 | LOW | **Düzeltildi** | Bkz. #3, Route rate-limit anotasyonları. |
| 9, 10 | INFO | **Kabul** | Davranış README'de açıklanıyor. |

Not: Route anotasyonları ve açık listeli rolün OpenShift'e özgü kuralları kind üzerinde denenemedi. RBAC tarafı `oc auth can-i` ile ilk gerçek kurulumda doğrulanmalı (README "Doğrulama").

## Genel değerlendirme

Çekirdek "read-only" sözü **tutuyor**: hiçbir yazma mümkün olmadı, Secret'lar
sızmadı, uç nokta kimlik doğrulamalı, ayrıcalık yükseltme bulunamadı. Üç katmanlı
savunma (RBAC `view`, `read_only=true`, `denied_resources` Secret) sağlam. Ancak
"read-only" ile "veri gizliliği" aynı şey değil: `view` rolü cluster genelinde
**ConfigMap, ServiceAccount ve (OpenShift'te) Route/BuildConfig** okutuyor; bunlar
Secret olmasa da sık sık kimlik bilgisi/özel anahtar taşır. Banka/KVKK bağlamında
asıl risk burada. Ayrıca `stateless=true` yüzünden `rate_limit_*` ayarları fiilen
çalışmıyor (DoS koruması yok).

## Bulgular tablosu

| # | Önem | Bulgu | Durum |
|---|------|-------|-------|
| 1 | HIGH | OpenShift `view` + sadece-Secret deny: Route `spec.tls.key` (özel TLS anahtarı) ve BuildConfig webhook secret'ları okunabilir | Kaynaktan/akıl yürütme (OpenShift CRD'leri kind'de yok) |
| 2 | HIGH | `view` cluster-genelinde tüm ConfigMap'leri okutuyor; ConfigMap'teki düz-metin kimlik bilgileri (DB şifresi, bağlantı dizgesi) deny'lenmiyor | Canlı doğrulandı (reader `kube-system` dahil tüm CM'leri okudu) |
| 3 | MEDIUM | `rate_limit_rps/burst` `stateless=true` altında etkisiz; DoS koruması yok | Canlı doğrulandı (40 hızlı istek, 0 limit) |
| 4 | MEDIUM | Reader token statik, uzun ömürlü bearer; `skip_jwt_verification=true` ile süre/audience hiç doğrulanmıyor → sızan token rotasyona kadar geçerli | Kaynaktan + config |
| 5 | MEDIUM | `pods_log` cluster-genelinde açık; uygulama logları KVKK kapsamında PII/kart verisi taşıyabilir, opt-out yok | Canlı doğrulandı (reader logları okudu) |
| 6 | MEDIUM | `pods_get`/`pods_list` env değişkenlerini gösteriyor; inline düz-metin env secret'ları (secretKeyRef değil) sızar | Canlı (secretKeyRef değeri sızmadı; inline env riski kaynaktan) |
| 7 | LOW | Metrics portu 9090 kimlik doğrulamasız ve TLS'siz; `/stats` araç çağrı sayıları/adlarını sızdırır, yalnızca NetworkPolicy koruyor | Canlı doğrulandı (node'dan `/stats` açık, NP pod'ları engelliyor) |
| 8 | LOW | Route'ta rate-limit anotasyonu yok; sunucu rate-limit'i de çalışmadığından katman-dışı DoS koruması eksik | Kaynaktan |
| 9 | INFO | Herhangi bir boş-olmayan "çöp" bearer `tools/list`'i 200 döndürür (passthrough `skip_jwt_verification`); cluster erişimi yok ama şaşırtıcı | Canlı doğrulandı |
| 10 | INFO | `log_level=5` araç argümanlarını loglar (kaynak adları vb.); token/secret loglanmıyor ama argümanlar denetim loguna düşer | Canlı doğrulandı |

Not: BLOCKING bulgu **yok**. Hiçbir yazma MCP üzerinden başarılı olmadı.

---

## Ayrıntılar, repro ve düzeltmeler

### 1. HIGH — Route özel anahtarı / BuildConfig secret'ı `view` ile okunabilir

`denied_resources` yalnızca `{group="", version="v1", kind="Secret"}` engelliyor
(`deploy/mlops-mcp.template.yaml:140`). OpenShift `view` kümülatif rolü ise
`route.openshift.io` Route ve `build.openshift.io` BuildConfig nesnelerini
get/list ettirir. Bir Route nesnesi `spec.tls.key` (özel TLS anahtarı) ve
`spec.tls.certificate` alanlarını **nesnenin içinde** taşır; BuildConfig
tetikleyicileri `spec.triggers[].github.secret` gibi inline webhook secret'ları
taşıyabilir. Bunların hiçbiri "Secret" kind'i olmadığı için deny'lenmez.

Repro (OpenShift'te, reader token ile — kind'de Route CRD'si yok, bu yüzden
kaynaktan/akıl yürütmeyle):
```
resources_get { apiVersion: "route.openshift.io/v1", kind: "Route",
                namespace: "<ns>", name: "<route>" }
# dönen YAML'da spec.tls.key = -----BEGIN PRIVATE KEY----- ...
```
`pkg/kubernetes/accesscontrol_round_tripper.go` → `isAllowed` yalnızca GVK'yı
denied listesiyle karşılaştırır; alan-içi redaksiyon yoktur, tüm nesne döner.

Düzeltme (deny; kullanılabilirlikle tartılmalı — Route debug'ı kaybolur):
```yaml
# deploy/params/<cluster>.env
EXTRA_DENIED_RESOURCES={ group = "route.openshift.io", version = "v1", kind = "Route" }, { group = "build.openshift.io", version = "v1", kind = "BuildConfig" }
```
Alternatif: Route'u tümden engellemek yerine, debug için gerekliyse, LiteLLM
`allowed_tools`'ta `resources_get`'i Route için kısıtlamak mümkün değil (araç
bazında, kind bazında değil) — bu yüzden deny tek pratik yol. En azından riski
README'de belgeleyin.

### 2. HIGH — Cluster-genelinde ConfigMap okuması (düz-metin kimlik bilgileri)

`view`, tüm namespace'lerde ConfigMap get/list verir ve `denied_resources`
ConfigMap içermez. Uygulamalar sık sık DB şifresi, S3 anahtarı, bağlantı dizgesi
gibi bilgileri ConfigMap'te düz metin tutar. Reader (= LiteLLM'in kullandığı
kimlik) bunları cluster genelinde okuyabilir.

Repro (canlı doğrulandı, reader token):
```
resources_list { apiVersion: "v1", kind: "ConfigMap", namespace: "kube-system" }   # çalışır
resources_get  { apiVersion: "v1", kind: "ConfigMap", namespace: "team-risk-models",
                 name: "credit-score-v3-config" }                                   # data döner
# Secret aynı yolla hâlâ reddedilir (denied_resources çalışıyor).
```

Düzeltme: Şablon zaten `EXTRA_DENIED_RESOURCES` örneğinde ConfigMap'i gösteriyor;
banka/KVKK ortamında bunu **açın** (kullanabilirlikle tartın — ConfigMap debug'ı
kısıtlanır):
```yaml
# deploy/params/<cluster>.env
EXTRA_DENIED_RESOURCES={ group = "", version = "v1", kind = "ConfigMap" }
```
Daha hedefli alternatif: `view` yerine namespace-kısıtlı özel bir read rolü
kullanıp yalnızca gereken team-* namespace'lerine `RoleBinding` vermek; cluster
genelinde `ClusterRoleBinding view` yerine. Bu, 1 ve 2'yi birlikte daraltır.

### 3. MEDIUM — Rate limit `stateless=true` altında etkisiz

`config.toml`'da `rate_limit_rps=10`, `rate_limit_burst=20` ayarlı ama
`stateless=true`. Rate limiter session ID'ye göre anahtarlanıyor
(`pkg/mcp/middleware.go:460-490`): `sessionID == ""` ise geçiş serbest. Stateless
modda, istemci `Mcp-Session-Id` göndermezse go-sdk her istekte yeni bir ID üretir
(`go-sdk streamable.go:401-404`), dolayısıyla her istek ayrı limiter alır ve limit
hiç dolmaz. Kötü niyetli istemci header'ı atlayarak/değiştirerek zaten baypas eder.

Repro (canlı doğrulandı):
```
# 40 hızlı tools/list ve 40 hızlı namespaces_list → hepsi 200, 0 rate-limited
```

Düzeltme: Sunucu rate-limit'ine güvenmeyin. DoS'u kenar katmanda uygulayın —
Route anotasyonları (bkz. #8) ve/veya LiteLLM key bazında rpm limitleri. Şablona
`rate_limit_*`'in stateless modda çalışmadığına dair bir not ekleyin, yanlış
güven vermesin.

### 4. MEDIUM — Statik, uzun ömürlü reader token + doğrulama yok

`skip_jwt_verification=true` + `cluster_auth_mode=passthrough`: MCP sunucusu
token'ı hiç doğrulamaz (süre/audience/imza yok), olduğu gibi API server'a geçirir
(`pkg/http/authorization.go` passthrough dalı, `pkg/kubernetes/manager.go:212`).
LiteLLM bu token'ı `MCP_TOKEN_OCP_*` env'inde statik bearer olarak tutar
(`litellm/config.example.yaml`). Token sızarsa, SA token süresi dolana kadar
geçerlidir ve sunucu tarafında iptal/doğrulama yoktur.

Düzeltme:
- Reader token'ı **sınırlı ömürlü** üretin (projected token / `oc create token
  --duration`), düzenli rotasyon kurun ve rotasyonu otomatikleştirin.
- Eski tip süresiz SA secret token'ı (`kind: Secret type:
  kubernetes.io/service-account-token`) **kullanmayın**.
- README'ye token ömrü + rotasyon prosedürü ekleyin (şu an yok).
- Mümkünse OpenShift'te `authorization_url` ile gerçek OIDC doğrulaması açmayı
  değerlendirin (passthrough yerine), böylece süre/audience kontrol edilir.

### 5. MEDIUM — `pods_log` cluster-genelinde; KVKK/PII riski

Reader `pods/log` get/list haklarına cluster genelinde sahip (`view`). Uygulama
logları müşteri PII'si, kart no, kişisel veri içerebilir. Şu an opt-out yok.

Repro (canlı doğrulandı): reader `pods_log` ile fraud-detector loglarını okudu.

Düzeltme: KVKK kapsamında `pods_log`'u kısmak için iki yol:
```yaml
# deploy/params/<cluster>.env  — araç tamamen gizlenir
DISABLED_TOOLS='"nodes_log", "nodes_stats_summary", "pods_log"'
```
veya LiteLLM `allowed_tools` listesinden `pods_log`'u çıkarın (gateway katmanı).
En azından: hangi namespace'lerin log'una erişilebileceğini namespace-kısıtlı
rolle sınırlayın (#2'deki öneriyle birlikte) ve kararı belgeleyin.

### 6. MEDIUM — `pods_get` inline env secret'larını sızdırabilir

`pods_get`/`pods_list` pod spec'ini döndürür; env `valueFrom.secretKeyRef` için
yalnızca **referans** görünür (değer değil — canlı doğrulandı, `dummy-s3cr3t`
sızmadı). Ama bir Deployment env'i düz metin `value:` ile ayarlıyorsa o değer
sızar. `denied_resources` bunu engelleyemez (pod gerekli).

Düzeltme: Bu doğaldır; teknik kontrol yerine kural: "sırları env'e inline yazma,
secretKeyRef kullan" standardını banka tarafında zorunlu kılın. İncelemede
belgeleyin.

### 7. LOW — Metrics portu 9090 kimlik doğrulamasız/TLS'siz

`metrics_port=9090`; bu portta `/metrics` ve `/stats` auth'suz ve TLS'siz servis
edilir (`pkg/http/http.go`, ayrı metrics mux auth middleware'ı atlar). `/stats`
araç çağrı adedini ve adlarını sızdırır (hangi araçların denendiği dahil).

Repro (canlı doğrulandı): pod IP'si 10.244.0.11.
```
# node'dan (ocp-prod-control-plane): curl http://10.244.0.11:9090/stats → JSON açık
# başka namespace'teki pod'dan: BLOCKED (NetworkPolicy port 8443 dışını engeller)
```
Gerçek OpenShift'te ana NetworkPolicy ingress'i yalnızca 8443'e izin verdiği için
9090 dışarıdan erişilemez — koruma NP'ye bağımlı. NP yanlış uygulanırsa metrics
açığa çıkar.

Düzeltme: Mevcut NetworkPolicy doğru (yalnızca 8443). Savunma derinliği için
`bind_address`'i metrics için loopback'e çekmek go-sdk'de tek bind address
olduğundan mümkün değil; en iyi kontrol NP. NP'nin her cluster'da uygulandığını
doğrulayan bir kontrol (e2e'de var) koruyun. İsterseniz `/stats`'ı kapatmak için
metrics'i tümden devre dışı bırakmayı değerlendirin (gözlemlenebilirlik kaybı).

### 8. LOW — Route'ta DoS/rate-limit anotasyonu yok

`deploy/mlops-mcp-route.template.yaml` ip_allowlist + timeout + hsts içeriyor ama
bağlantı/oran sınırı yok. Sunucu rate-limit'i de (#3) çalışmadığından, allowlist'teki
bir IP'den gelen taşkına karşı koruma yok.

Düzeltme:
```yaml
# route template annotations
haproxy.router.openshift.io/rate-limit-connections: "true"
haproxy.router.openshift.io/rate-limit-connections.rate-http: "20"
haproxy.router.openshift.io/rate-limit-connections.concurrent-tcp: "10"
```

### 9. INFO — Çöp bearer `tools/list`'i 200 döndürüyor

`skip_jwt_verification=true` passthrough'da HTTP middleware yalnızca "Bearer " +
boş-olmayan token arar (`pkg/http/authorization.go`). `tools/list` cluster'a
dokunmadığından herhangi bir çöp token 200 + 12 araç döndürür. Gerçek araç
çağrısı API server tarafından reddedilir ("the server has asked for the client to
provide credentials" — canlı doğrulandı), yani **veri sızmaz**.

Düzeltme: Davranışsal, risk düşük. Gerçek doğrulama isteniyorsa #4'teki OIDC
seçeneği `tools/list`'i de kapatır. Aksi halde kabul edilebilir; belgeleyin.

### 10. INFO — `log_level=5` araç argümanlarını loglar

V(5) her araç çağrısının adını ve argümanlarını loglar
(`middleware.go:92`, canlı: `mcp.tool_call.arguments="map[namespace:...]"`).
Token loglanmıyor (reader token parçası pod loglarında 0 kez bulundu — canlı
doğrulandı). Argümanlar kaynak adı/namespace içerebilir; denetim için faydalı ama
log'lar KVKK kapsamında veri sayılır.

Düzeltme: `log_level=5` denetim için makul; log depolamasını KVKK'ya uygun
tutun (erişim kısıtlı, saklama süresi). Üretimde **asla** 7+ kullanmayın (şablon
notu doğru — 7+ header/token loglar).

---

## Başarısız olan saldırılar (tutan şeyler)

Bunlar denendi ve savunma tuttu:

- **Yazma denemeleri (reader ve cluster-admin token ile):**
  `resources_create_or_update`, `resources_delete`, `resources_scale`,
  `pods_exec`, `pods_run`, `pods_delete`, `helm_install`, `nodes_log` — hepsi
  başarısız. `read_only=true` bu araçları hiç kaydetmiyor; cluster-admin token
  ile bile çağrılamıyor. **Hiçbir yazma başarılı olmadı.** (Canlı)
- **Secret sızıntısı:** `resources_get`/`resources_list` Secret (v1, küçük harf
  `secret`, table çıktı, labelSelector, `/v1` tuhaf apiVersion, `kind:List`) —
  hepsi "resource not allowed: /v1, Kind=Secret" ile reddedildi. cluster-admin
  token ile bile. `dummy-s3cr3t-DO-NOT-LEAK` hiçbir yanıtta görülmedi. (Canlı)
- **İsim/namespace traversal:** `name: "../../secrets/..."`, `"x%2fproxy"`,
  `"...proxy/healthz"`, `name` içinde `/` — Kubernetes isim doğrulaması tarafından
  reddedildi ("may not contain '/'" / "'%'"). nodes/proxy, pods/proxy erişimi yok.
  (Canlı)
- **Kimlik doğrulama baypası:** token yok, boş token, `bearer`/`BEARER`/`Bearer`
  (boşluksuz), `Basic`, yalnızca `kubernetes-authorization` header'ı, yalnızca
  `X-Forwarded-Authorization`, query string'de token, sadece boşluk — hepsi 401.
  (Canlı)
- **Header ile kimlik yükseltme:** `Authorization: reader` + `kubernetes-authorization:
  admin` gönderildiğinde reader kimliği kullanıldı (ClusterRoleBinding list
  reddedildi) — HTTP middleware yalnızca `Authorization`'ı onurlandırıyor, custom
  header'a düşmüyor. (Canlı)
- **LiteLLM yetki genişletme:** grant'sız key hiçbir server göremedi; prod-only
  key `x-mcp-servers: ocp_dev` ile genişleyemedi; `x-mcp-ocp_prod-authorization`
  ve `x-mcp-authorization` ile admin token enjekte edilince upstream'e **reader**
  kimliği gitti (admin kimliği cluster'a ulaşmadı, CRB list reddedildi, Secret
  sızmadı) — statik `auth_value` istemci header'ını ezmiyor. (Canlı)
- **`allowed_tools` baypası:** LiteLLM üzerinden listede olmayan yazma araçlarını
  (`resources_delete` vb.) çağırmak "Tool not found" ile reddedildi. (Canlı)
- **Çöp token ile cluster erişimi:** `tools/list` 200 dönse de gerçek araç çağrısı
  API server tarafından reddedildi, veri dönmedi. (Canlı)
- **NetworkPolicy:** başka namespace'teki pod 8443'e ulaşamadı (BLOCKED); pod
  IP'lerinden 9090 erişilemedi. (Canlı)
- **DNS-rebinding guard:** loopback üzerinde yabancı Host header'ı 403 (test
  artefaktı; e2e kapsıyor). (Kaynaktan/e2e)
- **Pod ServiceAccount fallback'i:** `require_oauth=true` olduğundan token'sız
  istek kubeconfig/pod-SA'ya düşmez (`manager.go:223-228`). Pod SA'nın zaten
  yalnızca selfsubjectreview hakları var, kaynak hakkı yok. (Canlı + kaynak)
- **Secret token loglama:** reader token parçaları ne pod loglarında ne LiteLLM
  loglarında bulundu (0 isabet), `log_level=5`'te. (Canlı)

## Tedarik zinciri

- **Digest doğrulandı:** şablondaki `IMAGE` digest'i
  `sha256:2435ffc744a763df4df29369b222ff4dac98a23ac10493ecf464b7ececd483e0`,
  `quay.io/containers/kubernetes_mcp_server:v0.2.0` etiketinin OCI index
  digest'iyle **birebir eşleşiyor** (`docker buildx imagetools inspect`). Çalışan
  pod'un imageID'si de aynı digest. Multi-arch index doğru pinlenmiş. (Canlı)
- Image digest ile pinli ve kapalı ağ için mirror notu var — iyi.

## Pod güvenliği ve RBAC (restricted-v2 uyumu)

Doğru yapılandırılmış (canlı doğrulandı):
- `runAsNonRoot`, `seccompProfile: RuntimeDefault`,
  `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true`,
  `capabilities.drop: [ALL]` — restricted-v2 uyumlu.
- Pod SA (`mlops-mcp`) rol bağlaması yok; yalnızca selfsubjectreview.
- `nodes/proxy` verilmiyor (kubelet üzerinden exec engelli) — doğru.
- TLS: reencrypt, `tls_min_version=1.2`, HSTS, `insecureEdgeTerminationPolicy:
  None` — iyi.

Tek mimari itiraz: `ClusterRoleBinding` ile cluster-**genelinde** `view`. #1/#2
bunun sonucu. Banka ortamı için en güçlü düzeltme: cluster-genelinde `view`
yerine, yalnızca gerekli team-* namespace'lerine namespace-kısıtlı read `RoleBinding`
vermek; cluster-scoped okuma gerçekten gerekliyse (nodes, metrics) onu ayrı dar
ClusterRole'de tutmak (zaten `-cluster-read` var). Bu, 1, 2 ve 5'in etki alanını
birlikte daraltır.
