# mlops-mcp

OpenShift kümeleri için **salt-okunur** MCP sunucusu. LiteLLM'in MCP gateway'ine eklenir. Her küme için bir kurulum yapılır (4–5 küme → 4–5 MCP sunucusu). Böylece LLM ajanları pod'ları, logları, event'leri ve kaynakları **okuyabilir**, hiçbir şeyi **değiştiremez**.

Sıfırdan sunucu yazılmadı. Red Hat'in de temel aldığı [`containers/kubernetes-mcp-server`](https://github.com/containers/kubernetes-mcp-server) (v0.2.0, Go) kullanıldı. "MCP server for Red Hat OpenShift" (OCP 4.22, Technology Preview) bu projenin bir çatalı. Bu repo şunları içeriyor:

- güvenli ayarları (`config.toml`),
- en az yetkili RBAC'ı,
- OpenShift Template'lerini,
- LiteLLM ayarını,
- uçtan uca testleri.

Kendi kodumuz yok, bakımı yapılacak bir sunucu da yok.

```
                        ┌──────────── OpenShift: prod ────────────────┐
┌──────────┐  HTTPS     │ Route (reencrypt, IP allowlist)             │
│ LiteLLM  │──Bearer───▶│   └─▶ mlops-mcp pod (read_only, TLS)        │
│ (MCP     │  <reader   │         └─▶ Kubernetes API  ◀─ RBAC: reader │
│ gateway) │   token>   └─────────────────────────────────────────────┘
│          │──────────▶ OpenShift: prod2 (aynı kurulum, kendi token'ı)
│          │──────────▶ OpenShift: uat   (aynı kurulum, kendi token'ı)
└──────────┘──────────▶ ...
     ▲
     │ x-litellm-api-key (sanal anahtar; hangi kümeleri görebileceği anahtara/takıma tanımlı)
  Ajan / sohbet uygulaması
```

## İçindekiler

- [Salt-okunur nasıl garanti ediliyor](#salt-okunur-nasıl-garanti-ediliyor)
- [Neler yapılabilir](#neler-yapılabilir)
- [Araçlar](#araçlar)
- [Erişilebilen kaynaklar](#erişilebilen-kaynaklar)
  - [Yeni veya özel (custom) bir kaynak eklemek](#yeni-veya-özel-custom-bir-kaynak-eklemek)
- [Kurulum (her küme için)](#kurulum-her-küme-için)
- [Token](#token)
- [LiteLLM'e ekleme](#litellme-ekleme)
- [Parametreler](#parametreler)
- [config.toml anahtarları](#configtoml-anahtarları)
- [Doğrulama](#doğrulama)
- [Yerel test (kind + LiteLLM, sahte veri)](#yerel-test-kind--litellm-sahte-veri)
- [Güvenlik notları ve sınırlar](#güvenlik-notları-ve-sınırlar)
- [Sorun giderme](#sorun-giderme)
- [Güncelleme](#güncelleme)

## Salt-okunur nasıl garanti ediliyor

Birbirinden bağımsız katmanlar var. Biri hatalı olsa bile diğerleri yazmayı engeller.

| # | Katman | Ne yapar | Nerede |
|---|---|---|---|
| 1 | **RBAC** | LiteLLM'in kullandığı kimlik (`mlops-mcp-reader` ServiceAccount) yalnız açık listedeki kaynaklarda `get/list/watch` yapabilir (bkz. [Erişilebilen kaynaklar](#erişilebilen-kaynaklar)). Yazma fiili yok. Secret, ConfigMap, Route ve BuildConfig de yok, çünkü bunlar parola veya TLS anahtarı taşıyabilir. `pods/exec` ve `nodes/proxy` de yok. Asıl garanti budur: sunucuda bir hata olsa bile API sunucusu yazmayı reddeder. | Template: `ClusterRole …-reader` |
| 2 | **`read_only = true`** | Yazan araçlar (`resources_create_or_update`, `resources_delete`, `resources_scale`, `pods_exec`, `pods_run`, `pods_delete`, `helm_install` …) **hiç kaydedilmez**, yani çağrılamazlar. Bu, cluster-admin token'ıyla gelen istek için de geçerli. | `config.toml` |
| 3 | **`denied_resources`** | Secret (her zaman), ConfigMap, Route ve BuildConfig (varsayılan) sunucuda engellenir. Token cluster-admin olsa bile okunamazlar, `api_resources_list` içinde de görünmezler. | `config.toml` |
| 4 | **LiteLLM `allowed_tools`** | Gateway yalnız listedeki 12 okuma aracını gösterir. Sunucunun ileride eklenebilecek yeni araçları kendiliğinden açılmaz. | `litellm/config.example.yaml` |
| 5 | **Kimlik doğrulama** | `/mcp` her istekte `Authorization: Bearer` ister (yoksa 401). Token Kubernetes API'ye olduğu gibi gider, doğrulamayı API sunucusu yapar. Pod'un kendi ServiceAccount'una hiçbir rol bağlı değil. | `require_oauth`, `cluster_auth_mode = "passthrough"` |
| 6 | **Ağ** | NetworkPolicy yalnız OpenShift router'ını ve (aynı kümedeyse) LiteLLM namespace'ini içeri alır. Route'ta IP allowlist ve hız sınırı var, TLS uçtan uca (reencrypt + service-ca). Metrics portu (9090) dışarı açık değil. | Template + Route template |
| 7 | **Pod sertleştirme** | non-root, `readOnlyRootFilesystem`, tüm capability'ler düşürülmüş, `seccomp: RuntimeDefault`, imaj digest ile sabit. OpenShift `restricted-v2` SCC ile çalışır. | Template |

Bu katmanlar kind üzerinde [test/e2e.py](test/e2e.py) ile doğrulandı (211 kontrol, bkz. [Yerel test](#yerel-test-kind--litellm-sahte-veri)). Bağımsız güvenlik incelemesi: [docs/guvenlik-incelemesi.md](docs/guvenlik-incelemesi.md).

## Neler yapılabilir

Ajan (veya sohbet eden kişi), doğal dille sorar; model aşağıdaki araçları kendisi seçip çağırır. Örnek sorular:

| Soru | Modelin kullandığı araçlar |
|---|---|
| "prod'da `team-fraud-models` içinde çöken pod var mı, neden?" | `pods_list_in_namespace` → `pods_log` (`previous=true` ile çökmeden önceki log) → `events_list` |
| "`credit-score` InferenceService hazır mı, kaç replika var?" | `resources_get` (`serving.kserve.io/v1beta1`, `InferenceService`) → `pods_list` (label ile) |
| "Hangi pod'lar OOMKilled oldu / sürekli restart ediyor?" | `pods_list` → `pods_get` (`lastState.terminated.reason`) |
| "GPU node'larında yük nasıl, en çok bellek kullanan pod hangisi?" | `nodes_top`, `pods_top` |
| "Bu namespace'te son 1 saatte hangi uyarı event'leri var?" | `events_list` |
| "KEDA bu model için gece kaça ölçekliyor?" | `resources_get` (`keda.sh/v1alpha1`, `ScaledObject`) |
| "Argo batch workflow'u neden başarısız oldu?" | `resources_get` (`argoproj.io/v1alpha1`, `Workflow`) → `pods_log` |
| "PVC'ler dolu mu, hangi StorageClass'ta?" | `resources_list` (`PersistentVolumeClaim`) |
| "prod ile uat'ta `fraud-detector` imajı aynı mı?" | `ocp_prod-resources_get` + `ocp_uat-resources_get` (`Deployment`), iki kümeyi karşılaştırır |

Yapılamayanlar: hiçbir şey oluşturulamaz, değiştirilemez, silinemez, ölçeklenemez veya yeniden başlatılamaz. Pod'a `exec` veya `port-forward` yapılamaz. Secret, ConfigMap, Route ve BuildConfig okunamaz. `watch` RBAC'ta verili ama MCP araçları akış (stream) tutmaz; her çağrı o anın görüntüsünü döner.

## Araçlar

Salt-okunur modda kalan araçlar (`core` toolset'i):

| Araç | Ne yapar |
|---|---|
| `namespaces_list`, `projects_list` | Namespace / OpenShift project listesi |
| `pods_list`, `pods_list_in_namespace`, `pods_get` | Pod listesi ve detay (durum, restart, node, label) |
| `pods_log` | Pod logu (`tail`, `previous` ile çökmeden önceki log) |
| `pods_top`, `nodes_top` | CPU/bellek kullanımı (metrics API) |
| `events_list` | Event'ler (CrashLoop, OOMKilled, FailedScheduling …) |
| `resources_list`, `resources_get` | Herhangi bir kaynak: Deployment, InferenceService, Route, PVC, ConfigMap … (Secret hariç) |
| `api_resources_list` | Kümedeki kaynak türleri |

Kapalı olanlar:

- **Yazan araçların hepsi** (`read_only` ile).
- **`nodes_log` ve `nodes_stats_summary`.** Bu ikisi `nodes/proxy` yetkisi ister. Bu yetki kubelet üzerinden pod'larda komut çalıştırmaya kadar gider, bu yüzden hiç verilmiyor. Araçlar da `DISABLED_TOOLS` ile gizli.
- **`config`, `helm` ve diğer toolset'ler.** Gerekmediği için açılmadı. `helm_list` Secret okuduğu için `denied_resources` ile zaten çalışmaz.

## Erişilebilen kaynaklar

Reader rolünün tamamı (yalnız `get`, `list`, `watch`; `metrics.k8s.io` için `get`, `list`):

| API grubu | Kaynaklar | Hangi araçla |
|---|---|---|
| core (`v1`) | `pods`, **`pods/log`**, `events`, `services`, `endpoints`, `persistentvolumeclaims`, `replicationcontrollers`, `resourcequotas`, `limitranges`, `serviceaccounts`, `namespaces`, `nodes`, `persistentvolumes` | `pods_*`, `events_list`, `namespaces_list`, `resources_get/list` |
| `apps` | `deployments`, `replicasets`, `statefulsets`, `daemonsets` | `resources_get/list` |
| `batch` | `jobs`, `cronjobs` | `resources_get/list` |
| `autoscaling` | `horizontalpodautoscalers` | `resources_get/list` |
| `policy` | `poddisruptionbudgets` | `resources_get/list` |
| `events.k8s.io` | `events` | `events_list` |
| `discovery.k8s.io` | `endpointslices` | `resources_get/list` |
| `networking.k8s.io` | `ingresses`, `networkpolicies` | `resources_get/list` |
| `storage.k8s.io` | `storageclasses` | `resources_get/list` |
| `metrics.k8s.io` | `pods`, `nodes` | `pods_top`, `nodes_top` |
| `project.openshift.io` | `projects` | `projects_list` |
| `apps.openshift.io` | `deploymentconfigs` | `resources_get/list` |
| `image.openshift.io` | `imagestreams`, `imagestreamtags` | `resources_get/list` |
| `serving.kserve.io` (OpenShift AI) | `inferenceservices`, `servingruntimes`, `inferencegraphs`, `trainedmodels` | `resources_get/list` |
| `keda.sh` | `scaledobjects`, `scaledjobs` | `resources_get/list` |
| `argoproj.io` | `workflows`, `cronworkflows`, `workflowtemplates` | `resources_get/list` |
| `kubeflow.org` | `notebooks`, `pytorchjobs` | `resources_get/list` |
| `ray.io` | `rayclusters`, `rayjobs`, `rayservices` | `resources_get/list` |

Kümede kurulu olmayan gruplar (örneğin Ray) zararsızdır, kural boşta kalır.

**Bilerek verilmeyenler:**

| Kaynak | Neden |
|---|---|
| `secrets`, `configmaps` | Parola ve bağlantı bilgisi |
| `routes` | `spec.tls.key` özel anahtar taşır |
| `buildconfigs` | Webhook secret'ları |
| `pods/exec`, `pods/attach`, `pods/portforward` | Komut çalıştırma ve tünel |
| `nodes/proxy`, `services/proxy` | Kubelet üzerinden exec'e kadar gider |
| `serviceaccounts/token` | Token üretme |
| Tüm yazma fiilleri | Salt-okunur |

### Yeni veya özel (custom) bir kaynak eklemek

MCP sunucusunda ya da LiteLLM'de değişiklik gerekmez. `resources_get` ve `resources_list` her türü okuyabilir; neyin okunacağını yalnız reader rolü belirler. Kural eklenmeden önce istek `… is forbidden` hatası alır, eklendikten sonra çalışır.

**1. Grup ve çoğul adı bulun:**

```bash
oc api-resources | grep -i modeldeployment
# NAME               SHORTNAMES   APIVERSION             NAMESPACED   KIND
# modeldeployments   mdep         mlops.example.com/v1   true         ModelDeployment
```

Kuralda kullanılacak değerler:

- `apiGroups`: `mlops.example.com` (APIVERSION'daki `/v1`'den önceki kısım)
- `resources`: `modeldeployments` (NAME sütunu, çoğul ve küçük harf)

**2. Yetkiyi verin. İki yol var:**

**a) Her kümede gerekiyorsa, template'e ekleyin.** `deploy/mlops-mcp.template.yaml` içindeki `…-reader` ClusterRole'üne kuralı yazın, sonra template'i her kümeye yeniden uygulayın:

```yaml
- apiGroups: [mlops.example.com]
  resources: [modeldeployments]
  verbs: [get, list, watch]
```

**b) Yalnız bazı kümelerde varsa, ayrı bir dosya kullanın.** Template'e dokunmadan [deploy/extra/read-custom-resources.example.yaml](deploy/extra/read-custom-resources.example.yaml) dosyasını kopyalayıp `apiGroups`/`resources` alanlarını doldurun. Dosyada küçük bir ClusterRole ve onu reader'a bağlayan bir ClusterRoleBinding var.

```bash
cp deploy/extra/read-custom-resources.example.yaml deploy/extra/read-modeldeployments.yaml
# apiGroups / resources alanlarını düzenleyin; metadata.name'i her ek dosyada farklı yapın
oc apply -f deploy/extra/read-modeldeployments.yaml
```

**3. Doğrulayın:**

```bash
SA=system:serviceaccount:mlops-mcp:mlops-mcp-reader
oc auth can-i list   modeldeployments.mlops.example.com --as $SA -A   # yes
oc auth can-i delete modeldeployments.mlops.example.com --as $SA -A   # no
```

Ardından modele sorun ("prod'daki ModelDeployment'ları listele"). Model `resources_list` aracını `apiVersion: mlops.example.com/v1`, `kind: ModelDeployment` ile çağırır.

**Kurallar:**

- **Fiiller:** Yalnız `get`, `list`, `watch`.
- **`resources: ["*"]` yazmayın:** Alt kaynakları (`exec`, `proxy`, `attach` gibi) da açar. Kaynakları tek tek yazın.
- **Gizli veri taşıyan türleri eklemeyin:** Parola, token veya özel anahtar taşıyan türleri (Secret benzeri CRD'ler) eklemeyin. Gerekirse `EXTRA_DENIED_RESOURCES` ile sunucuda da engelleyin.
- **Engel listesini kontrol edin:** Eklediğiniz tür `EXTRA_DENIED_RESOURCES` içinde olmamalı, yoksa sunucu yine reddeder.
- **Yetkiyi kaldırmak:** `oc delete -f deploy/extra/<dosya>.yaml` çalıştırın. Etkisi anında başlar, pod'u yeniden başlatmak gerekmez.

Bu akış test ortamında da çalışıyor: sahte bir `ModelDeployment` CRD'si, `deploy/extra` dosyasıyla açılıyor ve `test/e2e.py` ile kontrol ediliyor.

## Kurulum (her küme için)

### Önkoşullar

- Her kümede `cluster-admin` yetkisi. Template bir ClusterRole ve ClusterRoleBinding oluşturuyor.
- `oc` CLI.
- **İmaj build almak gerekmez.** Upstream hazır imaj yayınlıyor: `quay.io/containers/kubernetes_mcp_server`. İmaj UBI9-minimal tabanlı, non-root (UID 65532) ve amd64 ile arm64 için çok mimarili. Template bu imajı olduğu gibi kullanır. Kümeye özgü her şey (ayarlar, TLS, yetkiler) Template parametrelerinden, ConfigMap'ten ve Secret'tan gelir, imajın içinde kümeye özel hiçbir şey yok. Bu yüzden tek imaj tüm kümelerde çalışır.
- **İç registry (Nexus) kullanılacaksa:** `IMAGE` parametresine Nexus adresini yazın, digest'i koruyun:

  ```dotenv
  IMAGE=nexus.example.internal:8443/containers/kubernetes_mcp_server@sha256:2435ffc744a763df4df29369b222ff4dac98a23ac10493ecf464b7ececd483e0
  ```

  İmajın Nexus'a nasıl alındığı digest'i etkiler:

  | Yöntem | Digest |
  |---|---|
  | Nexus, quay.io için **proxy repo** | Aynı kalır, yukarıdaki digest çalışır. |
  | `skopeo copy --all` veya `oc image mirror` | Aynı kalır, tüm mimariler kopyalanır. |
  | Elle `docker pull` + `tag` + `push` | **Değişir.** Yalnız tek mimari push'lanır. Nexus'taki yeni digest'i yazın. |

  ```bash
  skopeo copy --all \
    docker://quay.io/containers/kubernetes_mcp_server@sha256:2435ffc744a763df4df29369b222ff4dac98a23ac10493ecf464b7ececd483e0 \
    docker://nexus.example.internal:8443/containers/kubernetes_mcp_server:v0.2.0
  skopeo inspect docker://nexus.example.internal:8443/containers/kubernetes_mcp_server:v0.2.0 | grep Digest   # kontrol
  ```

  Nexus kimlik doğrulaması istiyorsa ve kümenin global pull secret'ında tanımlı değilse:

  ```bash
  oc -n mlops-mcp create secret docker-registry nexus-pull --docker-server=nexus.example.internal:8443 \
    --docker-username=... --docker-password=...
  oc -n mlops-mcp secrets link mlops-mcp nexus-pull --for=pull
  ```

  Yalnız etiket (`:v0.2.0`) yazmak da çalışır. Ama biri Nexus'ta aynı etiketi üzerine yazarsa kümede farklı kod çalışır; digest bunu önler.

### 1. Parametre dosyası

Her küme için bir dosya hazırlayın:

```bash
cp deploy/params/example.env deploy/params/ocp-prod.env   # .gitignore: gerçek dosyalar repoya girmez
```

```dotenv
CLUSTER_NAME=ocp-prod
NAMESPACE=mlops-mcp
IMAGE=nexus.example.internal:8443/containers/kubernetes_mcp_server@sha256:2435ffc744a763df4df29369b222ff4dac98a23ac10493ecf464b7ececd483e0
LITELLM_NAMESPACE=litellm                       # LiteLLM bu kümedeyse namespace'i; değilse dokunmayın
ALLOWED_SOURCE_CIDRS=10.20.30.40/32 10.20.30.41/32   # LiteLLM kümesinin çıkış (egress) IP'leri
ROUTE_HOST=                                     # boş: <name>-<namespace>.apps.<küme domain>
ROUTE_RATE_HTTP=150                             # kaynak IP başına 3 saniyede en çok istek (router)
DISABLED_TOOLS='"nodes_log", "nodes_stats_summary"'
EXTRA_DENIED_RESOURCES='{ group = "", version = "v1", kind = "ConfigMap" }, { group = "route.openshift.io", version = "v1", kind = "Route" }, { group = "build.openshift.io", version = "v1", kind = "BuildConfig" }'
LOG_LEVEL=5
```

> `DISABLED_TOOLS` ve `EXTRA_DENIED_RESOURCES` doğrudan TOML dizisinin içine yazılır. Değeri tek tırnakla sarın, böylece içindeki çift tırnaklar korunur. Örnek: `EXTRA_DENIED_RESOURCES='{ group = "", version = "v1", kind = "ConfigMap" }'`

### 2. Sunucu

```bash
oc login https://api.prod.example.internal:6443
oc new-project mlops-mcp
oc process -f deploy/mlops-mcp.template.yaml --param-file=deploy/params/ocp-prod.env --ignore-unknown-parameters | oc apply -f -
oc -n mlops-mcp rollout status deploy/mlops-mcp
```

Bu komut şunları oluşturur:

- 2 ServiceAccount: pod için `mlops-mcp`, LiteLLM için `mlops-mcp-reader`.
- Okuma rolü (`…-reader` ClusterRole) ve bağlaması.
- `config.toml` ConfigMap'i.
- Service: service-ca TLS sertifikasını otomatik üretir.
- Deployment.
- NetworkPolicy.

### 3. Route (LiteLLM başka kümedeyse)

```bash
oc process -f deploy/mlops-mcp-route.template.yaml --param-file=deploy/params/ocp-prod.env --ignore-unknown-parameters | oc apply -f -
oc -n mlops-mcp get route mlops-mcp -o jsonpath='{.spec.host}'
```

- Route `reencrypt` tipinde. TLS, LiteLLM ile router arasında kurulur, router ile pod arasında yeniden kurulur. Pod tarafındaki sertifikayı OpenShift service-ca verir ve yeniler.
- `ALLOWED_SOURCE_CIDRS` dışındaki IP'ler router'da reddedilir.
- Router, kaynak IP başına 3 saniyede `ROUTE_RATE_HTTP` istekten fazlasını kabul etmez. Tüm LiteLLM trafiği aynı egress IP'lerden geldiği için değeri gateway'in toplam yüküne göre seçin.
- `ip_allowlist` anotasyonu OCP 4.14+ içindir. Daha eski bir sürümde `haproxy.router.openshift.io/ip_whitelist` kullanın.

LiteLLM aynı kümedeyse Route gerekmez. LiteLLM doğrudan `https://mlops-mcp.mlops-mcp.svc:8443/mcp` adresine bağlanır (bkz. [TLS güveni](#tls-güveni)).

### 4. Token

Bkz. [Token](#token). Her kümenin token'ı ayrıdır.

### 5. Diğer kümeler

Her küme için 1–4. adımları tekrarlayın. Değişen yalnız parametre dosyasıdır (`CLUSTER_NAME`, `ALLOWED_SOURCE_CIDRS`, gerekirse `IMAGE`).

## Token

LiteLLM her kümeye o kümenin `mlops-mcp-reader` token'ıyla bağlanır. Bu token'ın yetkisi yalnız okumadır (bkz. [Salt-okunur](#salt-okunur-nasıl-garanti-ediliyor)). Yine de bir kimlik bilgisidir; Secret olarak saklanmalıdır.

**Önerilen: süreli token.** Takvime bağlı olarak yenilenir.

```bash
oc -n mlops-mcp create token mlops-mcp-reader --duration=2160h > ocp-prod.token   # 90 gün
```

- Kümenin `--service-account-max-token-expiration` ayarı daha kısaysa token o süreyle verilir. Gerçek bitiş tarihini kontrol edin:

  ```bash
  cut -d. -f2 ocp-prod.token | base64 -d 2>/dev/null | grep -o '"exp":[0-9]*'
  ```

- Süre dolmadan yeni token üretin, LiteLLM Secret'ını güncelleyin ve LiteLLM'i yeniden başlatın.

**Alternatif: süresiz token.** Kurum politikası izin veriyorsa kullanılabilir:

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: mlops-mcp-reader-token
  namespace: mlops-mcp
  annotations:
    kubernetes.io/service-account.name: mlops-mcp-reader
type: kubernetes.io/service-account-token
```

```bash
oc -n mlops-mcp get secret mlops-mcp-reader-token -o jsonpath='{.data.token}' | base64 -d
```

Bu token, Secret silinene kadar geçerlidir.

**İptal.** `oc -n mlops-mcp delete secret mlops-mcp-reader-token` (süresiz token) veya ServiceAccount'u yeniden oluşturmak (süreli token'ların hepsi) erişimi anında keser.

## LiteLLM'e ekleme

Test edilen sürüm: LiteLLM **v1.113.5**. MCP gateway açık kaynak sürümde var. Anahtar/takım bazlı yetki için veritabanı (`DATABASE_URL`) gerekir.

### 1. Token'ları LiteLLM'e verin

LiteLLM OpenShift'te çalışıyorsa:

```bash
oc -n litellm create secret generic mlops-mcp-tokens \
  --from-file=MCP_TOKEN_OCP_PROD=ocp-prod.token \
  --from-file=MCP_TOKEN_OCP_PROD2=ocp-prod2.token \
  --from-file=MCP_TOKEN_OCP_UAT=ocp-uat.token \
  --from-file=MCP_TOKEN_OCP_TEST=ocp-test.token \
  --from-file=MCP_TOKEN_OCP_DEV=ocp-dev.token
oc -n litellm set env deploy/litellm --from=secret/mlops-mcp-tokens
rm -f ocp-*.token
```

### 2. `config.yaml`

[litellm/config.example.yaml](litellm/config.example.yaml) içindeki `mcp_servers` bloğunu ve `general_settings.require_key_mcp_access_defined` satırını mevcut config'inize ekleyin. Bir küme bloğu:

```yaml
general_settings:
  require_key_mcp_access_defined: true   # anahtar/takıma açıkça verilmeyen MCP sunucusu görünmez

mcp_servers:
  ocp_prod:                               # araç öneki: ocp_prod-pods_log ("-" kullanmayın, LiteLLM reddeder)
    url: https://mlops-mcp-mlops-mcp.apps.prod.example.internal/mcp
    transport: http                       # Streamable HTTP; sunucuda SSE yok
    server_id: ocp_prod                   # sabit id: URL değişince yetkiler kaybolmaz
    description: "OpenShift prod cluster (read-only)"
    auth_type: bearer_token               # → Authorization: Bearer <auth_value>
    auth_value: os.environ/MCP_TOKEN_OCP_PROD
    access_groups: [openshift_readonly]
    allowed_tools: [api_resources_list, events_list, namespaces_list, projects_list, nodes_top,
                    pods_list, pods_list_in_namespace, pods_get, pods_log, pods_top,
                    resources_list, resources_get]
```

| Anahtar | Açıklama |
|---|---|
| blok adı (`ocp_prod`) | Sunucu adı ve araç öneki. Yalnız harf, rakam ve `_` kullanılabilir. |
| `url` | Route adresi + `/mcp`. Aynı kümede `https://mlops-mcp.mlops-mcp.svc:8443/mcp`. |
| `transport` | `http` (Streamable HTTP). Açıkça yazın: API ile eklenen sunucularda varsayılan `sse`'dir ve bu sunucuda SSE yok. |
| `server_id` | Sabit kimlik. Yazılmazsa URL'den türetilir ve URL değişince anahtar/takım yetkileri boşa düşer. |
| `auth_type` / `auth_value` | `bearer_token` + kümenin reader token'ı (ortam değişkeninden). |
| `access_groups` | Birden çok kümeyi tek grupta vermek için. |
| `allowed_tools` | Gösterilecek araçlar (önek olmadan). Listede olmayan araç görünmez ve çağrılamaz. |

### 3. TLS güveni

- **Route kullanılıyorsa:** LiteLLM'in kümelerin router sertifikasına (genelde kurum CA'sı) güvenmesi gerekir.
- **Aynı kümede Service kullanılıyorsa:** OpenShift service CA'sına güvenmesi gerekir. LiteLLM namespace'inde bir ConfigMap oluşturup `service.beta.openshift.io/inject-cabundle: "true"` anotasyonunu ekleyin; `service-ca.crt` anahtarı otomatik dolar.

LiteLLM'in MCP istemcisi `SSL_CERT_FILE` ortam değişkenine bakar. Değişkene, kurum CA'sı ve service CA ile **public CA'ları birlikte** içeren bir bundle verin. Yalnız kurum CA'sını verirseniz, LiteLLM'in diğer dış bağlantıları kırılır.

```bash
SSL_CERT_FILE=/etc/pki/mlops/bundle.pem
```

Sertifika doğrulamasını kapatmayın (`ssl_verify: false` kullanmayın): token açık ağda gider.

### 4. Kim hangi kümeyi görecek

`require_key_mcp_access_defined: true` açıkken hiçbir anahtar, kendisine açıkça verilmeyen sunucuyu göremez.

```bash
# Tüm kümeler (access group ile):
curl -X POST "$LITELLM/key/generate" -H "Authorization: Bearer $MASTER" -H 'Content-Type: application/json' -d '{
  "key_alias": "mlops-agent",
  "object_permission": {"mcp_access_groups": ["openshift_readonly"]}
}'

# Yalnız prod ve yalnız pod/log araçları:
curl -X POST "$LITELLM/key/generate" -H "Authorization: Bearer $MASTER" -H 'Content-Type: application/json' -d '{
  "key_alias": "prod-oncall",
  "object_permission": {"mcp_servers": ["ocp_prod"],
                        "mcp_tool_permissions": {"ocp_prod": ["pods_list_in_namespace", "pods_log", "events_list"]}}
}'

# Takım için aynı alan: POST /team/new veya /team/update ile "object_permission"
```

> Bu ayar açıkken master key `/mcp-rest/tools/list` çağrısında `forbidden` alır. Bu beklenen bir davranıştır; sanal anahtar kullanın.

### 5. Kullanım

**MCP istemcisi** (Claude Code, Cursor, LangGraph, OpenAI Agents SDK …):

```
URL:    https://litellm.example.internal/mcp            (tüm izinli kümeler)
        https://litellm.example.internal/ocp_prod/mcp   (tek küme)
Header: x-litellm-api-key: Bearer sk-...
```

LiteLLM anahtarını `x-litellm-api-key` başlığında gönderin. `Authorization` başlığında göndermeyin.

**REST ile deneme:**

```bash
curl -s "$LITELLM/mcp-rest/tools/list?server_id=ocp_prod" -H "Authorization: Bearer $KEY"
curl -s -X POST "$LITELLM/mcp-rest/tools/call" -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"server_id":"ocp_prod","name":"pods_list_in_namespace","arguments":{"namespace":"team-risk-models"}}'
```

**Bir modelle:** Ajan döngüsü örneği [test/e2e.py](test/e2e.py) `llm_check` içinde.

1. Araçlar `/mcp-rest/tools/list` ile alınır.
2. Model `/v1/chat/completions` ile hangi aracı çağıracağını seçer.
3. Çağrı `/mcp-rest/tools/call` ile yine LiteLLM üzerinden yapılır.

LiteLLM'in `/v1/responses` + `server_url: litellm_proxy` otomatik yürütmesi testte yalnız tek tur araç çağırdı. Çok adımlı işler (önce pod'u bul, sonra logunu oku) için istemci tarafında döngü kurun.

## Parametreler

[deploy/mlops-mcp.template.yaml](deploy/mlops-mcp.template.yaml):

| Parametre | Varsayılan | Açıklama |
|---|---|---|
| `CLUSTER_NAME` | **zorunlu** | Kısa küme adı. Pod label'ına ve sunucunun modele verdiği talimata yazılır. |
| `NAMESPACE` | `mlops-mcp` | Kurulum namespace'i. Önce `oc new-project` ile oluşturun. |
| `NAME` | `mlops-mcp` | Tüm nesnelerin taban adı. Aynı namespace'te ikinci kurulum gerekirse değiştirin. |
| `IMAGE` | `quay.io/containers/kubernetes_mcp_server@sha256:2435ff…83e0` | v0.2.0, digest ile sabit. Kapalı ağda iç registry yolu yazılır. |
| `LITELLM_NAMESPACE` | `litellm` | Aynı kümedeki LiteLLM namespace'i (NetworkPolicy içeri alır). |
| `DISABLED_TOOLS` | `"nodes_log", "nodes_stats_summary"` | Ek gizlenecek araçlar. Örnek: logları kapatmak için `"pods_log"` ekleyin. |
| `EXTRA_DENIED_RESOURCES` | ConfigMap, Route, BuildConfig | Secret'a (her zaman engelli) ek olarak sunucuda engellenen türler. Rol bunları zaten vermez; bu ikinci bir kilit. Boş bırakmak bu kilidi kaldırır. |
| `LOG_LEVEL` | `5` | 5: her araç çağrısı loglanır (denetim izi). **7 ve üstünü kullanmayın**, header'lar (token) loglanır. |
| `REPLICAS` | `1` | Sunucu stateless; 2+ sorunsuz çalışır. |
| `CPU_REQUEST` / `MEMORY_REQUEST` | `50m` / `128Mi` | |
| `CPU_LIMIT` / `MEMORY_LIMIT` | `500m` / `512Mi` | |

[deploy/mlops-mcp-route.template.yaml](deploy/mlops-mcp-route.template.yaml):

| Parametre | Varsayılan | Açıklama |
|---|---|---|
| `ALLOWED_SOURCE_CIDRS` | **zorunlu** | Router'dan geçebilecek kaynak IP/CIDR'ler, boşlukla ayrılmış (LiteLLM kümesinin egress IP'leri). |
| `ROUTE_HOST` | boş | Boşsa OpenShift varsayılan host'u verir. |
| `ROUTE_RATE_HTTP` | `150` | Kaynak IP başına 3 saniyede en çok HTTP isteği. |
| `NAMESPACE`, `NAME` | `mlops-mcp` | Ana template ile aynı olmalı. |

İki template de aynı parametre dosyasıyla çalışır. Her birinin tanımadığı parametreler için `--ignore-unknown-parameters` kullanılır.

## config.toml anahtarları

ConfigMap `mlops-mcp-config` içindedir. Değiştirdikten sonra `oc -n mlops-mcp rollout restart deploy/mlops-mcp` çalıştırın. Tam liste upstream'deki [docs/configuration.md](https://github.com/containers/kubernetes-mcp-server/blob/v0.2.0/docs/configuration.md) dosyasında.

> v0.2.0 ile `--read-only`, `--port`, `--toolsets` gibi CLI bayrakları **kaldırıldı**. Ayarlar yalnız TOML'dan okunur, bilinmeyen anahtar varsa sunucu başlamaz.

| Anahtar | Değer | Neden |
|---|---|---|
| `port` | `"8443"` | MCP portu (HTTPS). Yol: `/mcp` (Streamable HTTP). |
| `metrics_port` | `"9090"` | `/metrics` ve `/stats` ayrı porta taşınır. Ana portta bu yollar kimlik doğrulamasız açık olurdu. 9090 Service'te yok ve NetworkPolicy ile kapalı. |
| `tls_cert`, `tls_key`, `require_tls`, `tls_min_version` | service-ca sertifikası, `true`, `"1.2"` | Pod'a giden trafik de şifreli. TLS olmadan sunucu başlamaz. |
| `stateless` | `true` | Oturum tutmaz: birden çok replika ve gateway arkası için uygun. |
| `cluster_provider_strategy` | `"in-cluster"` | Bulunduğu kümeye bağlanır (kubeconfig yok, ek `context` parametresi yok). |
| `toolsets` | `["core"]` | Yalnız pod/kaynak/event/node araçları. |
| `read_only` | `true` | Yalnız `readOnlyHint=true` araçlar kaydedilir. |
| `disabled_tools` | `nodes_log`, `nodes_stats_summary` | `nodes/proxy` gerektiren araçlar. |
| `denied_resources` | Secret + `EXTRA_DENIED_RESOURCES` (ConfigMap, Route, BuildConfig) | Sunucu seviyesinde engel; token ne olursa olsun geçerli. |
| `require_oauth` | `true` | `Authorization: Bearer` yoksa 401. |
| `skip_jwt_verification` | `true` | Token'ı sunucu yerelde doğrulamaz, Kubernetes API doğrular (TokenReview'e eşdeğer). OpenShift'in opak `sha256~` token'ları da çalışır. Açılışta bununla ilgili bir WARN logu beklenir. |
| `cluster_auth_mode` | `"passthrough"` | Çağıranın token'ı API'ye gider. Sorgular çağıranın RBAC'ı ile çalışır, API audit logunda `mlops-mcp-reader` görünür. |
| `log_level` | `5` | Araç çağrıları loglanır. |
| `server_instructions` | küme adı + kurallar | Modele "bu küme salt-okunur, Secret yok" bilgisini verir. |
| `[http] rate_limit_*` | **kullanılmıyor** | Sunucunun hız sınırı MCP oturumuna bağlı. `stateless` modda her istek yeni oturum sayıldığı için hiç devreye girmez (güvenlik testinde ölçüldü). Bu yüzden hız sınırı Route'ta ve LiteLLM anahtarlarında (`rpm_limit`) uygulanıyor. Eşzamanlı istek sayısını `max_in_flight` (varsayılan 64) sınırlar. |

## Doğrulama

Kurulumdan sonra her kümede çalıştırın:

```bash
H=https://$(oc -n mlops-mcp get route mlops-mcp -o jsonpath='{.spec.host}')
T=$(cat ocp-prod.token)
J='Content-Type: application/json'; A='Accept: application/json, text/event-stream'

curl -s "$H/healthz"                                                      # 200
curl -s -o /dev/null -w '%{http_code}\n' "$H/mcp" -H "$J" -H "$A" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'                     # 401 (token yok)
curl -s "$H/mcp" -H "Authorization: Bearer $T" -H "$J" -H "$A" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | grep -o '"name":"[a-z_]*"'   # yalnız okuma araçları
curl -s "$H/mcp" -H "Authorization: Bearer $T" -H "$J" -H "$A" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"resources_list","arguments":{"apiVersion":"v1","kind":"Secret"}}}'
                                                                          # resource not allowed: /v1, Kind=Secret

# RBAC (alt kaynaklarda --subresource şart; "pods/exec" yazmak "exec adlı pod" demek)
SA=system:serviceaccount:mlops-mcp:mlops-mcp-reader
oc auth can-i create pods --as $SA -A                       # no
oc auth can-i get secrets --as $SA -A                       # no
oc auth can-i create pods --subresource=exec --as $SA -A    # no
oc auth can-i get nodes --subresource=proxy --as $SA        # no
oc auth can-i list pods --as $SA -A                         # yes
```

## Yerel test (kind + LiteLLM, sahte veri)

Üç kind kümesi (`ocp-prod`, `ocp-uat`, `ocp-dev`), üç OpenShift kümesinin yerine geçer. Her birine gerçek template kurulur ve sahte MLOps iş yükleri eklenir:

- `credit-score-v3`: log yazan bir model.
- `fraud-detector-v1`: CrashLoop'a giren bir model.
- Sızmaması gereken sahte bir Secret.

```bash
./test/kind/up.sh       # kümeler + template + sahte veri + port-forward (localhost:18441-18443)
./test/litellm/up.sh    # LiteLLM v1.113.5 + Postgres, 3 MCP sunucusu kayıtlı (127.0.0.1:14000)
python3 test/e2e.py     # 211 kontrol (+1: --llm)
```

`e2e.py` neleri kontrol eder:

- Token olmadan, boş token ile ve sahte token ile istekler reddedilir.
- Yazan 8 aracın hiçbiri çağrılamaz; bu, **cluster-admin token'ıyla gelen istek için de** geçerli.
- Secret ve ConfigMap okuması reddedilir, değerleri hiçbir çıktıda görünmez.
- Okuma araçları sahte veride doğru sonuç döner: pod, log, event, node ve `deploy/extra` ile açılan özel bir kaynak (CRD).
- Reader kimliği 24 `can-i` sorgusundan geçer. Örneğin `exec`, `portforward`, `nodes/proxy`, `serviceaccounts/token`, `impersonate`, ConfigMap, Route ve BuildConfig yetkileri yok.
- Başka namespace'teki bir pod MCP portuna erişemez (NetworkPolicy).
- LiteLLM üzerinden:
  - 3 küme ve 36 araç görünür, yalnız okuma araçları.
  - Yalnız prod yetkili anahtar dev'e erişemez.
  - Yetkisiz anahtar hiçbir sunucuya erişemez.

Gerçek bir modelle uçtan uca deneme:

```bash
TEST_MODEL=deepseek/deepseek-flash TEST_MODEL_API_KEY=... ./test/litellm/up.sh
python3 test/e2e.py --llm
```

Model şu adımları izledi:

1. `pods_list_in_namespace` ile pod'ları listeledi.
2. `pods_log` ile hatalı pod'un logunu okudu.
3. `pods_log previous=true` ile çökmeden önceki logu okudu.

Sonunda şu cevabı verdi:

> "… `fraud-detector-v1-…` CrashLoopBackOff durumunda … `ERROR: feature table fraud_features_daily not found` hatasıyla çıkıyor …"

Test ortamının OpenShift'ten farkları:

- kind'da service-ca ve Route olmadığı için TLS sertifikası `up.sh` içinde openssl ile üretilir.
- LiteLLM, router yerine yalnız testte kullanılan bir NodePort üzerinden bağlanır ([test/kind/nodeport.yaml](test/kind/nodeport.yaml); gerçek kümeye uygulamayın).

Kapatmak için:

```bash
docker compose -f test/litellm/docker-compose.yml down -v
kind delete clusters ocp-prod ocp-uat ocp-dev
```

## Güvenlik notları ve sınırlar

Ayrıntılar ve bağımsız test sonuçları: [docs/guvenlik-incelemesi.md](docs/guvenlik-incelemesi.md).

- **Okuma küme geneli.** Reader rolü bir ClusterRoleBinding ile bağlı, yani listedeki kaynaklar tüm namespace'lerde okunur. Belirli namespace'lerle sınırlamak için iki adım yeter:
  1. `mlops-mcp-mlops-mcp-reader` ClusterRoleBinding'ini silin.
  2. İstediğiniz her namespace'te `oc -n <ns> create rolebinding mlops-mcp-reader --clusterrole=mlops-mcp-mlops-mcp-reader --serviceaccount=mlops-mcp:mlops-mcp-reader` çalıştırın.

  Bu durumda node, metrics ve namespace listesi çalışmaz (küme kapsamlı kaynaklar). İsterseniz onlar için ayrı, dar bir ClusterRoleBinding ekleyin.
- **Env değerleri.** Pod ve Deployment tanımları okunabildiği için, env'e düz yazılmış bir parola (`value: ...`) görünür. `secretKeyRef` ile verilen değerler görünmez, yalnız referans görünür; bu testte doğrulandı. Uygulamalarda `secretKeyRef` kullanılmalı.
- **Loglar kişisel veri içerebilir (KVKK).** `pods_log` açık. Log içeriği LiteLLM üzerinden modele gider. Model kurum içi değilse veya loglarda kişisel veri olabiliyorsa `DISABLED_TOOLS` listesine `"pods_log"` ekleyin.
- **Reader token'ı bir kimlik bilgisidir.** Yalnız okuyabilir, ama okuyabildiği her şeyi okur. LiteLLM Secret'ında tutun ve süreli token kullanıp düzenli yenileyin.
- **Hız sınırı.** Router IP başına sınırlar. Kişi veya uygulama bazında sınır için LiteLLM sanal anahtarlarına `rpm_limit` verin.
- **Tek kimlik.** Tüm LiteLLM kullanıcıları kümeye aynı `mlops-mcp-reader` kimliğiyle gider. Kişi bazlı ayrım LiteLLM katmanında yapılır: anahtar/takım yetkileri ve LiteLLM'in kendi logları. Kişi bazında Kubernetes RBAC isteniyorsa sunucunun OIDC + token exchange desteği var (upstream `docs/KEYCLOAK_OIDC_SETUP.md`). Bu kurulumda kullanılmadı.
- **Upstream güvenlik duyuruları.** Projenin bilinen tek duyurusu (GHSA-xq9m-mrj7-jv98, Kiali toolset'i) 0.1.2'de kapandı ve burada kullanılmayan `kiali` toolset'iyle ilgili. Yeni sürüme geçerken GitHub advisory sayfasına bakın.

## Sorun giderme

| Belirti | Sebep / çözüm |
|---|---|
| `Forbidden: invalid Host header` (403) | İstek pod'a loopback üzerinden geldi (`oc port-forward` veya sidecar proxy). MCP SDK'sının DNS-rebinding koruması bunu reddeder. Route ve Service üzerinden olmaz. Port-forward ile denerken `Host: localhost` kullanın. |
| LiteLLM `forbidden` (master key ile) | `require_key_mcp_access_defined: true` açık. Yetki tanımlanmış bir sanal anahtar kullanın. |
| LiteLLM `unreachable` / `ConnectError` | TLS güveni eksik (`SSL_CERT_FILE`), Route IP allowlist'i LiteLLM'in egress IP'sini içermiyor, ya da URL'nin sonunda `/mcp` yok. |
| `CERTIFICATE_VERIFY_FAILED: Missing Authority Key Identifier` | Python 3.13+ eksik uzantılı sertifikaları reddeder. service-ca ve kurum CA sertifikalarında bu sorun olmaz. Elle sertifika üretiyorsanız `subjectKeyIdentifier`/`authorityKeyIdentifier` ekleyin. |
| `Authentication failed - check cluster credentials` | Token'ın süresi dolmuş veya token başka kümeye ait. |
| Pod başlamıyor: `unknown flag` / `unknown key` | v0.2.0 yalnız TOML okur, CLI bayrağı kabul etmez. Bilinmeyen TOML anahtarında da başlamaz. |
| `pods_top` / `nodes_top` hata | Kümede metrics API yok veya `metrics.k8s.io` yetkisi eksik. |

## Güncelleme

1. Upstream release notlarını ve [docs/configuration-changes.md](https://github.com/containers/kubernetes-mcp-server/blob/main/docs/configuration-changes.md) dosyasını okuyun. TOML anahtarları sürümler arasında değişebilir.
2. Yeni digest'i alın: `docker buildx imagetools inspect quay.io/containers/kubernetes_mcp_server:vX.Y.Z`.
3. Testleri kind üzerinde yeni `IMAGE` ile çalıştırın. `python3 test/e2e.py` yeni bir araç görürse "only read tools are registered" kontrolü düşer; yeni aracı değerlendirin.
4. Gerekirse `allowed_tools` listesini güncelleyin, sonra kümelere sırayla uygulayın.
