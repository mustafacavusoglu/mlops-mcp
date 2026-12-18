# Varsayılan Kurulumla Farklar

Bu repo, [`containers/kubernetes-mcp-server`](https://github.com/containers/kubernetes-mcp-server) (v0.2.0) sunucusunu **kodunu değiştirmeden** kullanır. Fark yaratan her şey ayar, yetki, ağ, entegrasyon ve testtir.

Bu belge, sunucunun varsayılan (upstream) hâliyle bizim kurulumumuz arasındaki farkları ve her birinin nedenini anlatır. "Varsayılan" sütunu sunucunun v0.2.0 kaynak kodu, `docs/configuration.md` ve Helm chart'ı (`charts/kubernetes-mcp-server`) üzerinden kontrol edildi.

## Özet

| # | Konu | Varsayılan | Bizim kurulum |
|---|---|---|---|
| 1 | Yazma | Açık | Kapalı (`read_only`) |
| 2 | Kimlik doğrulama | Yok | Token zorunlu |
| 3 | Secret ve hassas türler | Okunabilir | Engelli |
| 4 | Yetki (RBAC) | Tanımsız | Açık listeli okuma rolü |
| 5 | Tehlikeli alt yetkiler | Tanımsız | Bilerek verilmedi, araçları gizli |
| 6 | Araç seti | `core` + `config` | `core`, isteğe bağlı salt-okunur metrikler |
| 7 | TLS | Düz HTTP | Uçtan uca TLS |
| 8 | Metrics | MCP portunda, kimlik doğrulamasız | Ayrı port, dışarıya kapalı |
| 9 | Ağ erişimi | Kısıtsız | NetworkPolicy + Route IP allowlist |
| 10 | Hız sınırı | Oturum başına (bizim modda işlemez) | Router seviyesinde |
| 11 | İmaj | `latest` | Digest ile sabit |
| 12 | Denetim izi | Araç çağrıları loglanmaz | Her araç çağrısı loglanır |
| 13 | Kurulum | Helm chart, tek küme | Parametrik Template, küme başına bir dosya |
| 14 | LiteLLM / Copilot | Yok | Hazır entegrasyon |
| 15 | Test | — | 250 otomatik kontrol + bağımsız güvenlik testi |

## Güvenlik

### 1. Yazma kapalı

- **Varsayılan:** `read_only = false`. Model kaynak oluşturabilir, güncelleyebilir, silebilir, ölçekleyebilir. Ayrıca pod'da komut çalıştırabilir (`pods_exec`), yeni pod başlatabilir (`pods_run`) ve Helm chart kurabilir (`helm_install`).
- **Bizde:** `read_only = true`. Yalnız `readOnlyHint=true` işaretli araçlar sunucuya kaydedilir; yazan araçlar hiç kaydedilmez, bu yüzden çağrılamazlar.
- **Neden:** "Salt-okunur, kesin" şartı. Bu kural istemciye değil sunucuya bağlıdır: cluster-admin token'ıyla gelen istek de yazamaz. Testte 8 yazma aracı hem reader hem cluster-admin token'ıyla denendi, hepsi reddedildi.
- **Nerede:** `deploy/mlops-mcp.template.yaml` → `config.toml` → `read_only`

### 2. Kimlik doğrulama zorunlu

- **Varsayılan:** `require_oauth = false`. `/mcp` adresine ulaşabilen herkes istek atabilir. İstekte token yoksa sunucu pod'un kendi ServiceAccount yetkisini kullanır.
- **Bizde:**
  - `require_oauth = true`, `skip_jwt_verification = true`, `cluster_auth_mode = "passthrough"`.
  - Her istek `Authorization: Bearer <token>` taşımak zorunda, yoksa 401 döner.
  - Token Kubernetes API'ye olduğu gibi gider, doğrulamayı ve yetkilendirmeyi API sunucusu yapar.
  - Pod'un kendi ServiceAccount'una hiçbir rol bağlı değil, yani token'sız bir "geri düşme" yolu da yok.
- **Neden:** Uç nokta kimliksiz açık kalmamalı. Ayrıca API audit logunda istekler `mlops-mcp-reader` kimliğiyle görünür.
- **Nerede:** `config.toml` → `require_oauth`, `skip_jwt_verification`, `cluster_auth_mode`; template'teki iki ServiceAccount

### 3. Secret ve hassas türler engelli

- **Varsayılan:** `denied_resources` boş. Çağıranın yetkisi varsa Secret'lar `resources_get` ve `resources_list` ile okunabilir.
- **Bizde:** Secret her zaman engelli. Varsayılan olarak ConfigMap, Route ve BuildConfig de engelli. Engelli türler `api_resources_list` çıktısında da görünmez.
- **Neden:** Secret açık. ConfigMap'lerde sık sık düz yazılmış parola olur. Route'un `spec.tls.key` alanında TLS özel anahtarı bulunabilir. BuildConfig webhook secret'ı taşıyabilir. Son üçü Fable güvenlik testinin HIGH bulgularıydı.
- **Nerede:** `config.toml` → `denied_resources`, parametre `EXTRA_DENIED_RESOURCES`

### 4. Açık listeli okuma rolü

- **Varsayılan:** Helm chart'ta hiçbir yetki tanımlı değil, yalnız ek rol bağlamak için boş kancalar var. Upstream dokümanı Kubernetes'in hazır `view` rolünü öneriyor.
- **Bizde:** `<NAME>-<NAMESPACE>-reader` ClusterRole'ü. Yalnız `get`, `list`, `watch` fiilleri var, kaynaklar tek tek yazılmış: pod, log, event, Deployment, Job, InferenceService, ScaledObject, Workflow vb. Tam liste README'de, "Erişilebilen kaynaklar" bölümünde.
- **Neden:** `view` rolü ConfigMap, Route ve BuildConfig'i de okutuyor. Engel sunucuda olsa bile, sızan bir token'la doğrudan API'ye gidilebilir. Asıl koruma RBAC'tır, bu yüzden bu türler rolde de yok.
- **Nerede:** `deploy/mlops-mcp.template.yaml` → ClusterRole `…-reader`; ek kaynaklar için `deploy/extra/`

### 5. Tehlikeli alt yetkiler bilerek yok

- **Varsayılan:** Tanımsız. Ne verileceği kurana kalmış.
- **Bizde:** Şu yetkiler bilerek verilmedi:
  - `pods/exec`, `pods/attach`, `pods/portforward`
  - `nodes/proxy` ve `services/proxy`
  - `serviceaccounts/token`, `impersonate`

  Bu yetkilere ihtiyaç duyan `nodes_log` ve `nodes_stats_summary` araçları da `disabled_tools` ile gizlendi.
- **Neden:** `nodes/proxy` yalnız `get` fiiliyle bile kubelet üzerinden pod'da komut çalıştırmaya kadar gider. Testte 24 `oc auth can-i` sorgusuyla doğrulandı.
- **Nerede:** Template → ClusterRole; `config.toml` → `disabled_tools`

### 6. Yalnız gerekli araç seti

- **Varsayılan:** `toolsets = ["core", "config"]`. İsteğe bağlı olarak `helm`, `kiali`, `kubevirt`, `tekton` ve gözlemlenebilirlik araçları da açılabilir.
- **Bizde:** Varsayılan olarak yalnız `core` (pod, log, event, kaynak, node, namespace). İsteğe bağlı olarak `observability/metrics` (Thanos/PromQL) açılabilir. Açıldığında:
  - Susturma araçları `read_only` ile düşer.
  - Thanos'a çağıranın token'ıyla gidilir.
  - Sorgular `guardrails = "all"` ile sınırlanır.
- **Neden:** Gereksiz yüzey yok. Bilinen tek upstream güvenlik duyurusu (GHSA-xq9m-mrj7-jv98) `kiali` araç setiyle ilgiliydi. İsteğe bağlı setlerin bazılarında yazan araçlar var.

### 7. Uçtan uca TLS

- **Varsayılan:** Düz HTTP, port 8080.
- **Bizde:**
  - HTTPS (8443). `require_tls = true`, en düşük TLS sürümü 1.2.
  - Sertifikayı OpenShift service-ca üretir ve yeniler.
  - Route `reencrypt` tipinde: trafik LiteLLM ile router arasında da, router ile pod arasında da şifreli.
- **Neden:** İstekler bearer token taşır, ağda düz metin gitmemeli.

### 8. Metrics dışarıya kapalı

- **Varsayılan:** `/metrics` ve `/stats` MCP portunda çalışır ve kimlik doğrulamasından muaftır. Kaynak: `pkg/http/authorization.go` → `infraPaths`. `/stats` hangi aracın kaç kez çağrıldığını gösterir.
- **Bizde:** `metrics_port = "9090"`. Bu iki yol ayrı porta taşındı; o port Service'te yok ve NetworkPolicy'de kapalı. MCP portunda kimlik doğrulamasız kalan tek yol `/healthz`.

### 9. Ağ erişimi kısıtlı

- **Varsayılan:** Kısıt yok.
- **Bizde:**
  - **NetworkPolicy:** Pod'a yalnız OpenShift router'ı ve `mlops-apps` namespace'i (LiteLLM) erişebilir. Testte başka namespace'teki bir pod'un erişemediği doğrulandı.
  - **Route IP allowlist:** Yalnız `ALLOWED_SOURCE_CIDRS` içindeki IP'ler (LiteLLM'in çıkış IP'leri) router'dan geçebilir.
  - HSTS ve `insecureEdgeTerminationPolicy: None`: düz HTTP kabul edilmez.

### 10. Hız sınırı router'da

- **Varsayılan:** `[http] rate_limit_rps/burst` MCP oturumu başına uygulanır.
- **Bizde:** Bu ayarı kullanmıyoruz, router'da IP başına hız sınırı var (`ROUTE_RATE_HTTP`). Eşzamanlı istek sayısını sunucunun `max_in_flight` ayarı (64) sınırlar.
- **Neden:** Birden çok replika ve gateway arkası için `stateless = true` kullanıyoruz. Bu modda her istek yeni bir oturum sayıldığı için sunucunun hız sınırı hiç devreye girmez. Fable testinde 40 hızlı istekte sıfır sınırlama ölçüldü.

### 11. Pod sertleştirme ve imaj sabitleme

- **Varsayılan:** Helm chart da pod'u sertleştirir: non-root, salt-okunur dosya sistemi, capability yok, seccomp. İmaj etiketi `latest`, `main` dalından her gün yeniden üretiliyor.
- **Bizde:**
  - Aynı sertleştirme Template'te var. OpenShift `restricted-v2` SCC ile uyumlu, `/tmp` boyutu sınırlı.
  - İmaj **digest ile** sabit (`v0.2.0`, `sha256:2435ff…83e0`).
  - İmaj Nexus'a aynalanabilir; yöntem README'de.
- **Neden:** Kümede çalışan kodun, testte çalışan kodla birebir aynı olması.

### 12. Denetim izi

- **Varsayılan:** `log_level = 0` (araç çağrıları loglanmaz).
- **Bizde:** `log_level = 5`: her araç çağrısı ve argümanları loglanır. Token loglanmaz; bu, testte pod ve LiteLLM loglarında doğrulandı.
- **Not:** 7 ve üstü seviyeler HTTP başlıklarını, dolayısıyla token'ı da loglar. README'de uyarısı var.

## Kurulum ve işletme

### 13. Parametrik, çok kümeli kurulum

- **Varsayılan:**
  - Tek küme için bir Helm chart.
  - Ingress varsayılan olarak açık.
  - OpenShift'e özgü parçalar (service-ca, reencrypt Route, IP allowlist) yok.
- **Bizde:**
  - Bir OpenShift Template (`deploy/mlops-mcp.template.yaml`) ve bir Route Template.
  - Kümeye özgü her şey `deploy/params/<küme>.env` dosyasında. 4–5 küme aynı komutla kurulur.
  - Özel kaynaklara (CRD) okuma izni template'e dokunmadan eklenir (`deploy/extra/`).

### 14. LiteLLM ve Copilot entegrasyonu

- **Varsayılan:** Yok.
- **Bizde:**
  - **`deploy/litellm/apply.sh`:** `mlops-apps` içindeki mevcut LiteLLM'e küme token'larını (Secret), küme listesini (`include` dosyası) ve güvenilen CA bundle'ını bağlar. Tekrar çalıştırılabilir.
  - **LiteLLM'de ikinci kilit:** `allowed_tools` ile yalnız 12 okuma aracı gösterilir. `require_key_mcp_access_defined` ile bir anahtar ya da takım yalnız kendisine verilen kümeleri görür.
  - **Copilot CLI / VS Code:** Hazır ayar dosyaları (`copilot/`). Kullanıcı yalnız kendi LiteLLM anahtarını bilir, küme token'ları LiteLLM'de kalır.

### 15. Test ve bağımsız inceleme

- **Varsayılan:** Kurulum için hazır bir test yok.
- **Bizde:**
  - `test/`: 3 kind kümesi, sahte MLOps iş yükleri ve iki LiteLLM (Docker'da ve küme içinde). **250 otomatik kontrol.**
  - Yazma denemeleri, Secret/ConfigMap sızıntısı, RBAC, NetworkPolicy, LiteLLM izinleri ve Copilot'un kullandığı `/mcp` ucu kontrol ediliyor.
  - Gerçek bir modelle ve Copilot CLI ile uçtan uca deneme yapıldı.
  - Fable ile bağımsız saldırı testi yapıldı. Rapor ve düzeltmeler: [guvenlik-incelemesi.md](guvenlik-incelemesi.md).

## Değiştirmediğimiz şeyler

- **Sunucu kodu.** Sürüm yükseltme, upstream'in yeni sürümüne geçip testleri yeniden çalıştırmaktan ibaret (README → "Güncelleme").
- **MCP protokolü ve araçların davranışı.** Araçlar upstream'deki gibi çalışır; biz yalnız hangilerinin açık olduğunu ve neye erişebildiklerini belirledik.
