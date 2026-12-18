# mlops-mcp

OpenShift kümeleri için **salt-okunur** MCP sunucusu. LiteLLM'in MCP gateway'ine eklenir. Her küme için bir kurulum yapılır (4–5 küme → 4–5 MCP sunucusu). Böylece LLM ajanları pod'ları, logları, event'leri ve kaynakları **okuyabilir**, hiçbir şeyi **değiştiremez**.

Sıfırdan sunucu yazılmadı. Red Hat'in de temel aldığı [`containers/kubernetes-mcp-server`](https://github.com/containers/kubernetes-mcp-server) (v0.2.0, Go) kullanıldı. "MCP server for Red Hat OpenShift" (OCP 4.22, Technology Preview) bu projenin bir çatalı. Bu repo şunları içeriyor:

- güvenli ayarları (`config.toml`),
- en az yetkili RBAC'ı,
- OpenShift Template'lerini,
- LiteLLM ayarını,
- uçtan uca testleri.

Kendi kodumuz yok, bakımı yapılacak bir sunucu da yok.

| Yol | Ne |
|---|---|
| [deploy/mlops-mcp.template.yaml](deploy/mlops-mcp.template.yaml) | Her kümeye kurulan MCP sunucusu: ayarlar, okuma yetkileri, Deployment, Service, NetworkPolicy |
| [deploy/mlops-mcp-route.template.yaml](deploy/mlops-mcp-route.template.yaml) | Route: TLS, IP allowlist, hız sınırı |
| [deploy/params/example.env](deploy/params/example.env) | Küme başına parametre dosyası örneği |
| [deploy/extra/](deploy/extra/) | Özel kaynaklara (CRD) ek okuma yetkisi örneği |
| [deploy/litellm/](deploy/litellm/) | LiteLLM tarafı (`mlops-apps`): küme listesi, token'lar, CA, `apply.sh` |
| [copilot/](copilot/) | Copilot CLI ve VS Code için hazır MCP ayarları |
| [.github/copilot-instructions.md](.github/copilot-instructions.md) | Bu repoda çalışan Copilot için kurallar (kurulumu Copilot'la yaparken) |
| [test/](test/) | kind kümeleri + LiteLLM ile sahte veride uçtan uca testler |
| [docs/varsayilan-kurulumla-farklar.md](docs/varsayilan-kurulumla-farklar.md) | Sunucunun varsayılan hâli ile bizim kurulum arasındaki farklar ve nedenleri |
| [docs/guvenlik-incelemesi.md](docs/guvenlik-incelemesi.md) | Bağımsız güvenlik testi raporu |

```mermaid
flowchart LR
    U["Ajan / Copilot / sohbet uygulaması"] -->|"x-litellm-api-key<br/>(kişinin sanal anahtarı)"| L["LiteLLM (mlops-apps)<br/>MCP gateway"]
    L -->|"HTTPS + Bearer reader token"| R1
    L -->|"HTTPS + Bearer reader token"| R2
    L -->|"HTTPS + Bearer reader token"| R3
    subgraph C1["OpenShift: prod"]
        R1["Route<br/>reencrypt, IP allowlist"] --> M1["mlops-mcp pod<br/>read_only, TLS"] --> A1["Kubernetes API<br/>RBAC: reader"]
    end
    subgraph C2["OpenShift: uat"]
        R2["Route"] --> M2["mlops-mcp pod"] --> A2["Kubernetes API"]
    end
    subgraph C3["OpenShift: dev ..."]
        R3["Route"] --> M3["mlops-mcp pod"] --> A3["Kubernetes API"]
    end
```

Her kümede aynı kurulum vardır; her kümenin kendi reader token'ı olur. Kullanıcı yalnız LiteLLM anahtarını bilir, küme token'ları LiteLLM'de kalır.

## İçindekiler

- [Canlıya alma kontrol listesi](#canlıya-alma-kontrol-listesi)
- [Salt-okunur nasıl garanti ediliyor](#salt-okunur-nasıl-garanti-ediliyor)
- [Neler yapılabilir](#neler-yapılabilir)
- [Araçlar](#araçlar)
- [Erişilebilen kaynaklar](#erişilebilen-kaynaklar)
  - [Yeni veya özel (custom) bir kaynak eklemek](#yeni-veya-özel-custom-bir-kaynak-eklemek)
- [Metrikler (Thanos)](#metrikler-thanos)
  - [Sınırlar günlük kullanımda engel olur mu?](#sınırlar-günlük-kullanımda-engel-olur-mu)
  - [Ön kontrol](#ön-kontrol-metrikleri-açmadan-önce-her-kümede)
- [Adım adım kurulum](#adım-adım-kurulum)
- [Kurulum (her küme için)](#kurulum-her-küme-için)
  - [İmaj ve iç registry (Nexus)](#i̇maj-ve-iç-registry-nexus)
- [Token](#token)
- [LiteLLM'e ekleme](#litellme-ekleme)
- [GitHub Copilot'a ekleme](#github-copilota-ekleme)
- [Parametreler](#parametreler)
- [config.toml anahtarları](#configtoml-anahtarları)
- [Doğrulama](#doğrulama)
- [Yerel test (kind + LiteLLM, sahte veri)](#yerel-test-kind--litellm-sahte-veri)
- [Güvenlik notları ve sınırlar](#güvenlik-notları-ve-sınırlar)
- [Sorun giderme](#sorun-giderme)
- [Güncelleme](#güncelleme)

## Canlıya alma kontrol listesi

Kurulumdan önce ve sonra bakılacaklar. Ayrıntılar bağlantılı bölümlerde.

**Karar verilecekler**

- [ ] **Pod logları (KVKK):** `pods_log` açık. Loglarda kişisel veri olabiliyorsa `DISABLED_TOOLS` listesine `"pods_log"` ekleyin. → [Güvenlik notları](#güvenlik-notları-ve-sınırlar)
- [ ] **Okuma kapsamı:** Okuma küme geneli. Yalnız belirli namespace'ler isteniyorsa ClusterRoleBinding yerine RoleBinding kullanın. → [Güvenlik notları](#güvenlik-notları-ve-sınırlar)
- [ ] **Metrikler:** Thanos metrikleri hangi kümelerde açılacak? Açılacaksa `TOOLSETS` parametresini ayarlayın ve `deploy/extra/read-metrics.yaml` dosyasını uygulayın. → [Metrikler](#metrikler-thanos)
- [ ] **Token süresi:** Varsayılan 90 gün. Yenileme takvime konmalı. → [Token](#token)

**Her MCP kümesinde**

- [ ] **İmaj:** Nexus'a `skopeo copy --all` (veya proxy repo) ile alındı, `IMAGE` parametresinde digest var. → [İmaj ve iç registry](#i̇maj-ve-iç-registry-nexus)
- [ ] **Parametre dosyası:** `deploy/params/<küme>.env` dolduruldu, template ve Route uygulandı. → [Kurulum](#kurulum-her-küme-için)
- [ ] **IP allowlist:** `ALLOWED_SOURCE_CIDRS` içinde LiteLLM kümesinin egress IP'leri var. **LiteLLM'in kendi kümesinde** buna kümenin node ağı (machine network) veya egress IP'si de eklendi; yoksa LiteLLM kendi kümesindeki MCP'ye bağlanamaz. → [Route](#3-route)
- [ ] **Doğrulama:** README'deki komutlar çalıştırıldı: `healthz` 200 döner, token'sız istek 401 alır, Secret okuması reddedilir, `oc auth can-i` sonuçları beklendiği gibi. → [Doğrulama](#doğrulama)

**LiteLLM kümesinde (`mlops-apps`)**

- [ ] **Token'lar:** `deploy/litellm/tokens.env` dolduruldu. `mcp_servers.yaml` içindeki URL'ler gerçek Route adresleriyle değiştirildi.
- [ ] **Uygulama:** `./deploy/litellm/apply.sh` çalıştırıldı.
- [ ] **LiteLLM ayarı:** LiteLLM `config.yaml` dosyasına `include: [/etc/litellm-mcp/mcp_servers.yaml]` ve `require_key_mcp_access_defined: true` eklendi, ardından `apply.sh` bir kez daha çalıştırıldı. → [LiteLLM config](#3-litellm-configyaml-bir-kerelik)
- [ ] **Sertifika güveni:** Router sertifikaları kurum CA'sıyla imzalı. Değilse, OpenShift'in kendi ingress CA'sı kümenin güvenilen CA listesine (`proxy/cluster` `trustedCA`) eklendi. → [TLS güveni](#4-tls-güveni)
- [ ] **Helm:** LiteLLM Helm ile kuruluysa `apply.sh`'ın eklediği env ve volume tanımları values dosyasına taşındı. Yoksa bir sonraki `helm upgrade` bunları siler. → [Uygulama](#2-uygulama)
- [ ] **Secret erişimi:** `oc -n mlops-apps policy who-can get secrets` çıktısı kontrol edildi. Token'ları yalnız MLOps ekibi okuyabiliyor. → [Uyarı](#güvenlik-notları-ve-sınırlar)
- [ ] **Anahtarlar:** Kullanıcı ve takım anahtarlarına `object_permission` verildi (hangi kümeler). Kişi bazında hız sınırı istiyorsanız `rpm_limit` de verin. → [Kim hangi kümeyi görecek](#5-kim-hangi-kümeyi-görecek)

**Copilot kullanılacaksa**

- [ ] **Politika:** Organizasyon yöneticisi "MCP servers in Copilot" politikasını açtı. Bu politika varsayılan olarak kapalı. → [Copilot](#github-copilota-ekleme)
- [ ] **İstemci makineler:** Kullanıcı makinelerinde `LITELLM_KEY` tanımlı. Kurum CA'sı makinenin sertifika deposunda yoksa `NODE_EXTRA_CA_CERTS` ayarlandı.

## Salt-okunur nasıl garanti ediliyor

Birbirinden bağımsız katmanlar var. Biri hatalı olsa bile diğerleri yazmayı engeller.

| # | Katman | Ne yapar | Nerede |
|---|---|---|---|
| 1 | **RBAC** | LiteLLM'in kullandığı kimlik (`mlops-mcp-reader` ServiceAccount) yalnız açık listedeki kaynaklarda `get/list/watch` yapabilir (bkz. [Erişilebilen kaynaklar](#erişilebilen-kaynaklar)). Yazma fiili yok. Secret, ConfigMap, Route ve BuildConfig de yok, çünkü bunlar parola veya TLS anahtarı taşıyabilir. `pods/exec` ve `nodes/proxy` de yok. Asıl garanti budur: sunucuda bir hata olsa bile API sunucusu yazmayı reddeder. | Template: `ClusterRole …-reader` |
| 2 | **`read_only = true`** | Yazan araçlar (`resources_create_or_update`, `resources_delete`, `resources_scale`, `pods_exec`, `pods_run`, `pods_delete`, `helm_install` …) **hiç kaydedilmez**, yani çağrılamazlar. Bu, cluster-admin token'ıyla gelen istek için de geçerli. | `config.toml` |
| 3 | **`denied_resources`** | Secret (her zaman), ConfigMap, Route ve BuildConfig (varsayılan) sunucuda engellenir. Token cluster-admin olsa bile okunamazlar, `api_resources_list` içinde de görünmezler. | `config.toml` |
| 4 | **LiteLLM `allowed_tools`** | Gateway yalnız listedeki 12 okuma aracını gösterir. Sunucunun ileride eklenebilecek yeni araçları kendiliğinden açılmaz. | `deploy/litellm/mcp_servers.yaml` |
| 5 | **Kimlik doğrulama** | `/mcp` her istekte `Authorization: Bearer` ister (yoksa 401). Token Kubernetes API'ye olduğu gibi gider, doğrulamayı API sunucusu yapar. Pod'un kendi ServiceAccount'una hiçbir rol bağlı değil. | `require_oauth`, `cluster_auth_mode = "passthrough"` |
| 6 | **Ağ** | NetworkPolicy yalnız OpenShift router'ını ve (aynı kümedeyse) LiteLLM namespace'ini içeri alır. Route'ta IP allowlist ve hız sınırı var, TLS uçtan uca (reencrypt + service-ca). Metrics portu (9090) dışarı açık değil. | Template + Route template |
| 7 | **Pod sertleştirme** | non-root, `readOnlyRootFilesystem`, tüm capability'ler düşürülmüş, `seccomp: RuntimeDefault`, imaj digest ile sabit. OpenShift `restricted-v2` SCC ile çalışır. | Template |

Sunucunun varsayılan hâlinde bu katmanların çoğu kapalı: yazma açık, kimlik doğrulama yok, Secret'lar okunabilir. Madde madde karşılaştırma: [docs/varsayilan-kurulumla-farklar.md](docs/varsayilan-kurulumla-farklar.md).

Bu katmanlar kind üzerinde [test/e2e.py](test/e2e.py) ile doğrulandı (261 kontrol, bkz. [Yerel test](#yerel-test-kind--litellm-sahte-veri)). Bağımsız güvenlik incelemesi: [docs/guvenlik-incelemesi.md](docs/guvenlik-incelemesi.md).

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
| "credit-score modelinin son 1 saatteki p95 gecikmesi ve istek hızı ne?" * | `execute_range_query` (PromQL) |
| "GPU kullanımı en yüksek model hangisi?" * | `list_metrics` → `execute_instant_query` |
| "Şu an ateşlenen alarmlar neler?" * | `execute_instant_query` (`ALERTS{alertstate="firing"}`) |

\* [Metrikler (Thanos)](#metrikler-thanos) açıksa.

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

İsteğe bağlı `observability/metrics` toolset'i (bkz. [Metrikler (Thanos)](#metrikler-thanos)):

| Araç | Ne yapar |
|---|---|
| `execute_instant_query`, `execute_range_query` | PromQL sorgusu (anlık / zaman aralığı; aralık sonucu özet istatistik olarak döner) |
| `list_metrics`, `get_label_names`, `get_label_values` | Hangi metrikler ve label'lar var |

`get_series` varsayılan olarak gizli: guardrail'ler bu aracı kapsamıyor ve tek çağrıyla bütün Thanos'u tarayabiliyor.

Kapalı olanlar:

- **Yazan araçların hepsi** (`read_only` ile). Metrik setindeki `create_silence`, `update_silence` ve `delete_silence` de bunlara dahil.
- **`nodes_log` ve `nodes_stats_summary`.** Bu ikisi `nodes/proxy` yetkisi ister. Bu yetki kubelet üzerinden pod'larda komut çalıştırmaya kadar gider, bu yüzden hiç verilmiyor. Araçlar da `DISABLED_TOOLS` ile gizli.
- **`get_alerts`, `get_silences`.** `ALERTMANAGER_URL` ister. Varsayılan olarak gizli. Ateşlenen alarmlar PromQL ile de görülebilir: `ALERTS{alertstate="firing"}`.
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

## Metrikler (Thanos)

İsteğe bağlı. Açılan kümede model, kümenin **kendi Thanos Querier'ına** PromQL ile soru sorabilir. Bu Thanos, OpenShift'in izleme yığınıdır (`openshift-monitoring`). Hem küme metriklerini hem de user workload monitoring ile toplanan uygulama metriklerini (vLLM, KServe, kendi model metrikleriniz) kapsar. Kod gerekmez; sunucunun kendi `observability/metrics` toolset'i kullanılır.

**Açmak için (o kümede):**

1. Parametre dosyasına ekleyin, ardından template'i yeniden uygulayın:

   ```dotenv
   TOOLSETS='"core", "observability/metrics"'
   # PROMETHEUS_URL varsayılanı: https://thanos-querier.openshift-monitoring.svc:9091
   ```

2. Reader'a metrik okuma yetkisi verin:

   ```bash
   oc apply -f deploy/extra/read-metrics.yaml   # reader → cluster-monitoring-view
   ```

3. LiteLLM tarafında bir şey yapmanız gerekmez. `deploy/litellm/mcp_servers.yaml` içindeki `allowed_tools` listesinde metrik araçları zaten var; toolset'i kapalı kümelerde bu satırların bir etkisi yok.

**Nasıl çalışır:**

- Sunucu Thanos'a **çağıranın token'ıyla** gider (`auth_mode = "header"`). Kümede çağıran LiteLLM'in reader token'ıdır. Thanos önündeki kube-rbac-proxy bu token'ın `cluster-monitoring-view` yetkisini kontrol eder. Yetkisi olmayan token 403 alır; bu testte doğrulandı.
- TLS, OpenShift'in pod'a koyduğu service CA ile doğrulanır. Sertifika doğrulamasını kapatma seçeneği sunucuda yok.
- `read_only` modunda susturma (silence) oluşturma, güncelleme ve silme araçları yüklenmez.
- `guardrails = "all"` bazı tehlikeli sorgu kalıplarını reddeder. Model bu durumda sorguya label ekleyip tekrar dener. Reddedilenler:
  - açık `__name__` eşleyicisi (`{__name__=~".+"}`),
  - label seçicisi olmayan metrik sorgusu,
  - çok yüksek kardinaliteli metrik,
  - çok değerli bir label üzerinde geniş regex. Eşik `METRICS_MAX_LABEL_CARDINALITY` (500); az değerli label'da `{model=~".*"}` geçer.

Thanos'u korumak için kurulumda ayarlanabilen parametreler:

| Parametre | Varsayılan | Etkisi |
|---|---|---|
| `METRICS_GUARDRAILS` | `all` | Sorgu kontrollerinin hepsi açık. Thanos `/api/v1/status/tsdb` ucunu desteklemiyorsa `!tsdb` yapın. Asla `none` yapmayın. |
| `METRICS_MAX_METRIC_CARDINALITY` | `20000` | Bundan fazla seriye sahip bir metrik sorgulanamaz. Düşürdükçe ağır metrikler kapanır. |
| `METRICS_MAX_LABEL_CARDINALITY` | `500` | Bundan fazla değeri olan bir label'da geniş regex (`=~".*"`) kullanılamaz. |
| `DISABLED_TOOLS` | `… "get_series"` | Guardrail'in kapsamadığı `get_series` gizli. Gerekirse `get_label_names` ve `get_label_values` da eklenebilir. |

> [!WARNING]
> **Guardrail tam bir DoS koruması değil.** Fable testinde şu sorgular guardrail'den geçti ve Thanos'ta tüm veriyi taradı:
> - `{job!=""}`
> - `count by (__name__)({job=~".+"})`
> - uzun aralıklı alt sorgular (`[30d:1s]`)
>
> `get_label_names`, `get_label_values` ve `list_metrics` araçlarında guardrail çalışmıyor. En ağırı olan `get_series` bu yüzden varsayılan olarak gizli. Geriye kalan güvence Thanos'un kendi sınırları. Thanos'un varsayılan sınırları şunlar: sorgu zaman aşımı 2 dakika (`--query.timeout`), aynı anda en fazla 20 sorgu (`--query.max-concurrent`). Prod Thanos'u açmadan önce bu değerlerin kümede değiştirilmediğini kontrol edin: `oc -n openshift-monitoring get deploy thanos-querier -o yaml | grep -E 'query.timeout|max-concurrent'`.

### Sınırlar günlük kullanımda engel olur mu?

Sunucunun kaynak koduna göre sınırların gerçek davranışı ve yaklaşık 10 kişilik bir ekip için etkisi:

| Sınır | Nasıl çalışır | Etkisi |
|---|---|---|
| Kardinalite (`METRICS_MAX_METRIC_CARDINALITY`, 20000) | Sorgudaki label filtresine bakmaz, metriğin **kümedeki toplam** seri sayısına bakar. Thanos yalnız en büyük 10 metriği raporladığı için yalnız onlar takılabilir. | GPU (DCGM), vLLM ve kendi model metrikleri genelde ilk 10'da olmaz, takılmaz. Büyük kümelerde `container_memory_*`, `container_cpu_*` veya `apiserver_*_bucket` 20 bini geçebilir. O zaman `container_memory_working_set_bytes{namespace="team-x"}` bile reddedilir. |
| Label regex (`METRICS_MAX_LABEL_CARDINALITY`, 500) | Yalnız her değeri kapsayan regex'e (`=~".*"`, `=~".+"`) bakar. | `pod=~"credit-score.*"` gibi normal filtreler etkilenmez. |
| Label zorunluluğu | Label'sız sorgu (`DCGM_FI_DEV_GPU_UTIL`) reddedilir. | Model hatayı görür, `{namespace="…"}` ekleyip tekrar dener. Testte kendi kendine yaptı. |
| Eşzamanlılık | Thanos aynı anda varsayılan 20 sorgu çalıştırır. Her MCP sorgusu sırayla yaklaşık 3 Thanos isteği yapar. | 10 kişi için yeterli. |

Anlık pod CPU/bellek kullanımı için Thanos gerekmez. `pods_top` bunu Kubernetes metrics API'sinden alır ve bu sınırlara takılmaz. Thanos geçmiş için gerekir: "son 1 saatte GPU kullanımı", "dün gece gecikme" gibi.

**Uygulama metrikleri:** vLLM, KServe ve kendi exporter'larınızın metrikleri yalnız kümede user workload monitoring açıksa Thanos'ta bulunur:

```bash
oc -n openshift-monitoring get cm cluster-monitoring-config -o yaml | grep enableUserWorkload   # true olmalı
```

### Ön kontrol (metrikleri açmadan önce, her kümede)

```bash
# 1) Thanos Querier var mı?
oc -n openshift-monitoring get svc thanos-querier                       # 9091 portu görünmeli

# 2) En büyük 10 metrik ve seri sayıları
oc -n openshift-monitoring exec prometheus-k8s-0 -c prometheus -- \
  curl -s localhost:9090/api/v1/status/tsdb | jq '.data.seriesCountByMetricName'

# 3) Thanos sınırları değiştirilmiş mi?
oc -n openshift-monitoring get deploy thanos-querier -o yaml | grep -E 'query.timeout|max-concurrent'
```

- **2. adımdaki listede sorgulanmak istenen bir metrik 20 bini geçiyorsa** (örneğin `container_memory_working_set_bytes`), o kümenin parametre dosyasında `METRICS_MAX_METRIC_CARDINALITY` değerini bu sayının biraz üstüne çekin (örneğin `100000`).
- **Kurulumdan sonraki ilk sorgu `status/tsdb` hatası verirse**, o kümede `METRICS_GUARDRAILS=!tsdb` yapın. Bu ayar iki kardinalite sınırını kapatır; label zorunluluğu ve `__name__` engeli çalışmaya devam eder.

### Bilmeniz gerekenler

- **Kapsam:** `cluster-monitoring-view` kümedeki **tüm** namespace'lerin metriklerini okutur. Metriklerde Secret değeri bulunmaz. Ama şunlar görünür:
  - pod, namespace ve model adları, trafik ve kaynak kullanımı,
  - kube-state-metrics üzerinden **Secret, ConfigMap ve ServiceAccount adları**, pod label'ları, imaj adları.

  Uygulamalar metrik label'larına kişisel veri koyuyorsa (müşteri no, e-posta vb.) bu veri de modele gider (KVKK). Sunucu namespace bazında daraltma yapamaz.
- **Güvenilmeyen veri:** Metrik label'larını, logları ve event'leri kümedeki iş yükleri yazar. Fable, kötü niyetli bir exporter'ın label'larına koyduğu "talimatların" modele olduğu gibi ulaştığını gösterdi (prompt injection). Bu yüzden `server_instructions` modele bu verilerin güvenilmez olduğunu söylüyor. Asıl güvence, hiçbir yazma aracı olmaması: model kandırılsa bile değiştirebileceği bir şey yok.
- **İlk kurulumda kontrol:** Guardrail her sorguda Thanos'un `/api/v1/status/tsdb` ucunu çağırır. Eski Thanos Querier sürümlerinde (< 0.40) bu uç yoksa her sorgu hata verir. Böyle olursa guardrail'i tamamen kapatmayın (`none` kullanmayın); yalnız o kontrolü kapatın: `METRICS_GUARDRAILS=!tsdb`.
- **`PROMETHEUS_URL` yalnız küme içi servis olmalı.** Sunucunun Prometheus istemcisi yönlendirmeleri (redirect) izler ve token'ı yeni adrese de gönderir. Bu adres dış veya güvenilmeyen bir adres olursa token oraya gidebilir (Fable LOW L1).
- **`create` fiili:** Rolde `prometheuses/api` üzerinde `create` fiili görünür. Bu yalnız Thanos'un HTTP POST ile gelen sorguyu yetkilendirme biçimidir, kümede hiçbir şey oluşturmaz.
- **Alertmanager:** `get_alerts` ve `get_silences` için `ALERTMANAGER_URL` ayarlanmalı ve bu iki araç `DISABLED_TOOLS` listesinden çıkarılmalı. Ayrıca Alertmanager okuma yetkisi gerekir. Bu yol test ortamında denenmedi.
- **Merkezi Thanos:** Küme dışındaki merkezi bir Thanos (`PROMETHEUS_URL` ile verilen) reader token'ını tanımıyorsa çalışmaz. Sunucu yalnız iki şekilde kimlik gösterebiliyor: çağıranın token'ı veya kendi ServiceAccount'u. Her kümenin kendi `thanos-querier`'ını kullanmak en sorunsuz yol.

## Adım adım kurulum

Bu bölüm baştan sona sırayla uygulanacak şekilde yazıldı; GitHub Copilot gibi bir ajana da "bu bölümü uygula" diye verilebilir. Ayrıntılar bağlantılı bölümlerde. Repodaki [.github/copilot-instructions.md](.github/copilot-instructions.md) dosyası Copilot'a uyması gereken kuralları verir.

**A. Her MCP kümesi için** (örnek `ocp-prod`; kümeye cluster-admin ile login):

```bash
# 1. Parametre dosyası
cp deploy/params/example.env deploy/params/ocp-prod.env
#    Doldurun: CLUSTER_NAME, IMAGE (Nexus yolu + digest), ALLOWED_SOURCE_CIDRS.
#    Metrikler açılacaksa: TOOLSETS='"core", "observability/metrics"'  (önce "Ön kontrol" bölümü)

# 2. Kontrol: oluşacak ayarı görün (read_only = true, require_oauth = true olmalı)
oc process -f deploy/mlops-mcp.template.yaml --param-file=deploy/params/ocp-prod.env --ignore-unknown-parameters \
  -o jsonpath='{.items[?(@.kind=="ConfigMap")].data.config\.toml}'

# 3. Kurulum
oc new-project mlops-mcp
oc process -f deploy/mlops-mcp.template.yaml       --param-file=deploy/params/ocp-prod.env --ignore-unknown-parameters | oc apply -f -
oc process -f deploy/mlops-mcp-route.template.yaml --param-file=deploy/params/ocp-prod.env --ignore-unknown-parameters | oc apply -f -
oc apply -f deploy/extra/read-metrics.yaml          # yalnız metrikler açıksa
oc -n mlops-mcp rollout status deploy/mlops-mcp

# 4. Token (LiteLLM için) ve Route adresi
oc -n mlops-mcp create token mlops-mcp-reader --duration=2160h      # → deploy/litellm/tokens.env: MCP_TOKEN_OCP_PROD=...
oc -n mlops-mcp get route mlops-mcp -o jsonpath='{.spec.host}'      # → deploy/litellm/mcp_servers.yaml: url
```

5. [Doğrulama](#doğrulama) komutlarını çalıştırın: `healthz` 200 döner, token'sız istek 401 alır, Secret okunamaz, `can-i` sonuçları beklendiği gibi.

**B. LiteLLM kümesinde, bir kez** (bütün kümeler bittikten sonra):

1. `deploy/litellm/mcp_servers.yaml`: Her küme için bir blok olsun, `url` alanına o kümenin Route adresini yazın, kullanılmayan blokları silin.
2. `deploy/litellm/tokens.env`: `tokens.env.example` dosyasından kopyalayın ve her kümenin token'ını yazın.
3. Çalıştırın:

   ```bash
   oc login <LiteLLM kümesi>
   ./deploy/litellm/apply.sh
   ```

4. LiteLLM `config.yaml` dosyasına `include` satırını ve `require_key_mcp_access_defined: true` ayarını ekleyin, sonra `apply.sh` komutunu bir kez daha çalıştırın. → [LiteLLM config](#3-litellm-configyaml-bir-kerelik)
5. Kullanıcı anahtarlarını oluşturun (`object_permission`). → [Kim hangi kümeyi görecek](#5-kim-hangi-kümeyi-görecek)
6. Deneme:

   ```bash
   curl -s "$LITELLM/mcp-rest/tools/list" -H "Authorization: Bearer $KEY"
   ```

   Her kümenin araçları önekli görünmeli: `ocp_prod-pods_log` …

**C. Kullanıcı makinesinde (Copilot):** [GitHub Copilot'a ekleme](#github-copilota-ekleme). `~/.copilot/mcp-config.json` dosyasını yazın, `export LITELLM_KEY=sk-...` çalıştırın, `copilot` içinde `/mcp list` ile bağlantıyı kontrol edin.

**Asla yapılmayacaklar:**
- `read_only`, `require_oauth` veya `denied_resources` ayarlarını değiştirmeyin.
- `test/kind/` altındaki dosyaları gerçek kümeye uygulamayın.
- Token'ları ve `tokens.env` dosyasını git'e eklemeyin.
- `METRICS_GUARDRAILS=none` kullanmayın.

## Kurulum (her küme için)

### Önkoşullar

- Her kümede `cluster-admin` yetkisi. Template bir ClusterRole ve ClusterRoleBinding oluşturuyor.
- `oc` CLI.

### İmaj ve iç registry (Nexus)

**Build almak gerekmez.** Upstream hazır imaj yayınlıyor: `quay.io/containers/kubernetes_mcp_server`. İmaj UBI9-minimal tabanlı, non-root (UID 65532) ve amd64 ile arm64 için çok mimarili. Template bu imajı olduğu gibi kullanır. Kümeye özgü her şey (ayarlar, TLS, yetkiler) Template parametrelerinden, ConfigMap'ten ve Secret'tan gelir, imajın içinde kümeye özel hiçbir şey yok. Bu yüzden tek imaj tüm kümelerde çalışır.

`IMAGE` parametresine Nexus adresini yazın, digest'i koruyun:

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
LITELLM_NAMESPACE=mlops-apps                    # LiteLLM bu kümedeyse namespace'i (bkz. NetworkPolicy)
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

### 3. Route

```bash
oc process -f deploy/mlops-mcp-route.template.yaml --param-file=deploy/params/ocp-prod.env --ignore-unknown-parameters | oc apply -f -
oc -n mlops-mcp get route mlops-mcp -o jsonpath='{.spec.host}'
```

LiteLLM her kümeye Route üzerinden bağlanır. Buna LiteLLM'in kendi çalıştığı küme de dahil; böylece tek bir CA bundle'ı (OpenShift trusted CA) hepsini kapsar.

- **TLS:** Route `reencrypt` tipinde. TLS, LiteLLM ile router arasında kurulur, router ile pod arasında yeniden kurulur. Pod tarafındaki sertifikayı OpenShift service-ca verir ve yeniler.
- **IP allowlist:** `ALLOWED_SOURCE_CIDRS` dışındaki IP'ler router'da reddedilir.
  - Diğer kümeler için LiteLLM kümesinin egress IP'lerini yazın.
  - LiteLLM'in kendi kümesi için, router'a pod'dan gelen trafiğin kaynak IP'sini yazın. Bu genelde node ağıdır (machine network CIDR), egress IP tanımlıysa o IP'dir.
- **Hız sınırı:** Router, kaynak IP başına 3 saniyede `ROUTE_RATE_HTTP` istekten fazlasını kabul etmez. Tüm LiteLLM trafiği aynı egress IP'lerden geldiği için değeri gateway'in toplam yüküne göre seçin.
- **Eski OpenShift:** `ip_allowlist` anotasyonu OCP 4.14+ içindir. Daha eski bir sürümde `haproxy.router.openshift.io/ip_whitelist` kullanın.

### 4. Token

Bkz. [Token](#token). Her kümenin token'ı ayrıdır. Token'lar LiteLLM'e [deploy/litellm/apply.sh](#litellme-ekleme) ile verilir.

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

- Süre dolmadan yeni token üretin, `deploy/litellm/tokens.env` dosyasını güncelleyin ve `./deploy/litellm/apply.sh` komutunu tekrar çalıştırın.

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

LiteLLM `mlops-apps` namespace'inde çalışıyor varsayılır. Gerekli her şey [deploy/litellm/](deploy/litellm/) içinde:

| Dosya | Ne işe yarar |
|---|---|
| `mcp_servers.yaml` | Küme listesi: URL, token değişkeni, izinli araçlar. LiteLLM'e `include:` ile eklenir. |
| `tokens.env.example` | Küme başına reader token'ı. `tokens.env` olarak kopyalanır; git'e girmez. |
| `trusted-ca.yaml` | OpenShift'in güvenilen CA bundle'ını (public CA'lar + kurum CA'sı) dolduracağı ConfigMap. |
| `apply.sh` | Hepsini `mlops-apps`'e uygular ve mevcut LiteLLM Deployment'ına bağlar. Tekrar çalıştırılabilir. |

### 1. Küme listesi ve token'lar

[deploy/litellm/mcp_servers.yaml](deploy/litellm/mcp_servers.yaml) içinde her küme için bir blok var. URL'leri kendi Route adreslerinizle değiştirin, kullanmadığınız blokları silin:

```yaml
mcp_servers:
  ocp_prod:                               # araç öneki: ocp_prod-pods_log ("-" kullanmayın, LiteLLM reddeder)
    url: https://mlops-mcp-mlops-mcp.apps.prod.example.internal/mcp
    transport: http                       # Streamable HTTP; sunucuda SSE yok
    server_id: ocp_prod                   # sabit id: URL değişince yetkiler kaybolmaz
    description: "OpenShift prod cluster (read-only)"
    auth_type: bearer_token               # → Authorization: Bearer <auth_value>
    auth_value: os.environ/MCP_TOKEN_OCP_PROD
    static_headers:                       # reader token'ını sabitler (aşağıya bakın)
      Authorization: os.environ/MCP_TOKEN_OCP_PROD
    access_groups: [openshift_readonly]
    allowed_tools: [api_resources_list, events_list, namespaces_list, projects_list, nodes_top,
                    pods_list, pods_list_in_namespace, pods_get, pods_log, pods_top,
                    resources_list, resources_get]
```

| Anahtar | Açıklama |
|---|---|
| blok adı (`ocp_prod`) | Sunucu adı ve araç öneki. Yalnız harf, rakam ve `_` kullanılabilir. |
| `url` | Route adresi + `/mcp`. |
| `transport` | `http` (Streamable HTTP). Açıkça yazın: API ile eklenen sunucularda varsayılan `sse`'dir ve bu sunucuda SSE yok. |
| `server_id` | Sabit kimlik. Yazılmazsa URL'den türetilir ve URL değişince anahtar/takım yetkileri boşa düşer. |
| `auth_type` / `auth_value` | `bearer_token` + kümenin reader token'ı (ortam değişkeninden). |
| `static_headers.Authorization` | **Aynı token, değiştirilmeden.** LiteLLM bir istemcinin `x-mcp-<sunucu>-authorization` başlığıyla kendi token'ını göndermesine izin veriyor; normalde bu token `auth_value`'nun yerine geçer (Fable M1). `static_headers` en son uygulandığı için istemci ne gönderirse göndersin kümeye her zaman reader kimliği gider. `apply.sh` token'ları bu yüzden `Bearer <token>` biçiminde saklar. Testte 5 farklı başlık ve admin token'ıyla denendi, hepsinde reader kimliği kaldı. |
| `access_groups` | Birden çok kümeyi tek grupta vermek için. |
| `allowed_tools` | Gösterilecek araçlar (önek olmadan). Listede olmayan araç görünmez ve çağrılamaz. |

Token'ları yazın. Her token'ı o kümeye `oc login` olup alın (bkz. [Token](#token)):

```bash
cp deploy/litellm/tokens.env.example deploy/litellm/tokens.env
# MCP_TOKEN_OCP_PROD=eyJhbGci...   (her küme için bir satır; adlar mcp_servers.yaml ile aynı)
```

### 2. Uygulama

LiteLLM'in çalıştığı kümeye login olun ve betiği çalıştırın:

```bash
oc login https://api.<litellm-kümesi>:6443
./deploy/litellm/apply.sh
# farklıysa: NAMESPACE=mlops-apps DEPLOYMENT=litellm CONTAINER=litellm ./deploy/litellm/apply.sh
```

Betik önce `tokens.env` dosyasında boş token var mı, `mcp_servers.yaml` dosyasının istediği her değişken var mı diye bakar; eksik varsa hiçbir şey yapmadan durur. Sonra `mlops-apps` içinde şunları yapar:

1. ConfigMap `mlops-mcp-servers` oluşturur (`mcp_servers.yaml`). Pod'da `/etc/litellm-mcp/` altına bağlanır.
2. Secret `mlops-mcp-tokens` oluşturur (`tokens.env`). Container'a `MCP_TOKEN_*` ortam değişkenleri olarak (`secretKeyRef`) eklenir.
3. ConfigMap `mlops-mcp-trusted-ca` oluşturur. OpenShift bunu güvenilen CA bundle'ıyla doldurur. `/etc/litellm-mcp-ca/` altına bağlanır ve `SSL_CERT_FILE` bu dosyayı gösterir.
   - `SSL_CERT_FILE` zaten başka bir değere ayarlıysa betik ona dokunmaz, yalnız uyarır. O durumda mevcut bundle'ın Route sertifikalarına güvenmesi gerekir.
4. LiteLLM Deployment'ını yeniden başlatır.

LiteLLM Deployment'ına yalnız ortam değişkeni ve volume eklenir, başka hiçbir şeye dokunulmaz. Betik tekrar çalıştırılabilir: token yenilerken veya yeni küme eklerken aynı komutu çalıştırın.

> LiteLLM Helm ile kuruluysa bir sonraki `helm upgrade` bu eklemeleri silebilir. O durumda aynı env/volume tanımlarını Helm values dosyasına taşıyın veya betiği upgrade'den sonra yeniden çalıştırın.

### 3. LiteLLM `config.yaml` (bir kerelik)

LiteLLM'in kendi config dosyasına şu satırları ekleyin, sonra `apply.sh`'ı bir kez daha çalıştırın (yeniden başlatma için):

```yaml
include:
  - /etc/litellm-mcp/mcp_servers.yaml

general_settings:
  require_key_mcp_access_defined: true   # mevcut general_settings bloğunun içine ekleyin
```

`require_key_mcp_access_defined: true`, anahtara veya takıma açıkça verilmeyen MCP sunucusunu görünmez yapar.

### 4. TLS güveni

`trusted-ca.yaml` ConfigMap'ine OpenShift'in Cluster Network Operator'ı `ca-bundle.crt` anahtarını koyar. İçinde sistem CA'ları ve kümenin ek güvenilen CA'sı (`proxy/cluster` `trustedCA`, genelde kurum CA'sı) bulunur.

- Router sertifikaları kurum CA'sıyla imzalıysa başka bir şey gerekmez.
- Router hâlâ OpenShift'in kendi ürettiği ingress sertifikasını kullanıyorsa o CA'yı kümenin ek güvenilen CA'sına eklemek gerekir:

  ```bash
  oc -n openshift-config-managed get cm default-ingress-cert -o jsonpath='{.data.ca-bundle\.crt}'
  ```

  Bu CA'yı `proxy/cluster` `trustedCA` içine ekleyin. Diğer kümelerin ingress CA'ları için de aynısı geçerli.

Sertifika doğrulamasını kapatmayın (`ssl_verify: false` kullanmayın): token açık ağda gider.

### 5. Kim hangi kümeyi görecek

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

### 6. Kullanım

**MCP istemcisi** (GitHub Copilot, Claude Code, Cursor, LangGraph, OpenAI Agents SDK …):

```
URL:    https://litellm.example.internal/mcp            (anahtarın izinli olduğu tüm kümeler)
        https://litellm.example.internal/ocp_prod/mcp   (tek küme)
Header: x-litellm-api-key: Bearer sk-...
```

LiteLLM anahtarını `x-litellm-api-key` başlığında gönderin, `Authorization` başlığında göndermeyin. Copilot için hazır ayarlar: [GitHub Copilot'a ekleme](#github-copilota-ekleme).

**REST ile deneme:**

```bash
curl -s "$LITELLM/mcp-rest/tools/list?server_id=ocp_prod" -H "Authorization: Bearer $KEY"
curl -s -X POST "$LITELLM/mcp-rest/tools/call" -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"server_id":"ocp_prod","name":"pods_list_in_namespace","arguments":{"namespace":"team-risk-models"}}'
```

**Kendi ajanınızda:** Ajan döngüsü örneği [test/e2e.py](test/e2e.py) `llm_check` içinde.

1. Araçlar `/mcp-rest/tools/list` ile alınır.
2. Model `/v1/chat/completions` ile hangi aracı çağıracağını seçer.
3. Çağrı `/mcp-rest/tools/call` ile yine LiteLLM üzerinden yapılır.

LiteLLM'in `/v1/responses` + `server_url: litellm_proxy` otomatik yürütmesi testte yalnız tek tur araç çağırdı. Çok adımlı işler (önce pod'u bul, sonra logunu oku) için istemci tarafında döngü kurun.

## GitHub Copilot'a ekleme

Copilot, MCP sunucusu olarak **LiteLLM'e** bağlanır, kümelere doğrudan bağlanmaz. Böylece kullanıcıda yalnız kendi LiteLLM anahtarı bulunur, küme token'ları LiteLLM'de kalır. Kişi hangi kümeleri görebiliyorsa (anahtarına tanımlı olanlar) yalnız onlar gelir.

**Önkoşullar:**

- Her kullanıcı için `object_permission` tanımlanmış bir LiteLLM sanal anahtarı (bkz. [Kim hangi kümeyi görecek](#5-kim-hangi-kümeyi-görecek)). Anahtarı ortam değişkeninde tutun: `export LITELLM_KEY=sk-...`
- **Copilot Business/Enterprise kullanılıyorsa**, organizasyon yöneticisinin **"MCP servers in Copilot"** politikasını açması gerekir. Bu politika varsayılan olarak kapalı. Kurum bir MCP registry/allowlist kullanıyorsa LiteLLM adresi oraya eklenmeli.
- LiteLLM adresinin sertifikası kurum CA'sıyla imzalıysa makinenin bu CA'ya güvenmesi gerekir (bkz. [TLS](#tls)).

### Copilot CLI

Ayar dosyası `~/.copilot/mcp-config.json` ([copilot/mcp-config.example.json](copilot/mcp-config.example.json)):

```json
{
  "mcpServers": {
    "openshift": {
      "type": "http",
      "url": "https://litellm.example.internal/mcp",
      "headers": { "x-litellm-api-key": "Bearer ${LITELLM_KEY}" },
      "tools": ["*"]
    }
  }
}
```

```bash
export LITELLM_KEY=sk-...
copilot
> /mcp list            # openshift: connected
> prod'da team-fraud-models içinde çöken pod var mı, neden?
```

- **`${LITELLM_KEY}`:** Açılışta ortamdan okunur, anahtar dosyaya yazılmaz. Süslü parantezli yazın; düz `$LITELLM_KEY` desteklenmez.
- **Tek küme:** URL'yi `…/ocp_prod/mcp` yapın. Birden çok kümeyi ayrı sunucu olarak da ekleyebilirsiniz (`ocp_prod`, `ocp_uat` …).
- **Komutla ekleme:** `copilot mcp add --transport http --header "x-litellm-api-key: Bearer \${LITELLM_KEY}" openshift https://litellm.example.internal/mcp`. Anahtarı komuta açık yazmayın; hem shell geçmişine hem dosyaya düşer.
- **Etkileşimli ekleme:** Copilot içinde `/mcp add` formu da var: Name, Type: HTTP, URL ve HTTP Headers alanlarını doldurup Ctrl+S.
- **Repo bazında ayar:** Repo kökünde `.mcp.json` veya `.github/mcp.json` (aynı biçim) de okunur. Bu dosyalar yalnız klasöre güven onayı verildikten sonra yüklenir.
- **Onay sormadan çalıştırma:**
  - `copilot --allow-tool='openshift'` bu sunucunun tüm araçlarına izin verir. Tüm araçlar zaten salt-okunur.
  - `--allow-tool='openshift(ocp_prod-pods_log)'` gibi tek araç da verilebilir.
  - Etkileşimsiz kullanım: `copilot -p "…" --allow-tool='openshift'`.
- **Kontrol:** `/mcp get openshift` araçları gösterir. `copilot --log-level debug` ile ayrıntılı log alınır; loglar `~/.copilot/logs/` altında.

Testte gerçek bir Copilot CLI (1.0.128) oturumu bu ayarla test kümesindeki LiteLLM'e bağlandı. `pods_list_in_namespace` ve `pods_log` araçlarını çağırıp çöken pod'u ve sebebini buldu (`fraud_features_daily not found`).

### VS Code (Copilot Chat, Agent modu)

İki yol var:

**a) Copilot CLI ile ortak ayar (önerilen).** VS Code'un yeni "Copilot harness" altyapısı aynı `~/.copilot/mcp-config.json` dosyasını okur. CLI için yaptığınız ayar VS Code'da da görünür. `LITELLM_KEY` değişkeninin VS Code'u başlatan ortamda tanımlı olması gerekir; macOS'ta VS Code'u terminalden `code .` ile açmak en kolayı.

**b) Repo veya profil bazında `.vscode/mcp.json`.** Bu yöntem anahtarı ilk açılışta sorar ve VS Code'un güvenli deposunda saklar ([copilot/vscode-mcp.example.json](copilot/vscode-mcp.example.json)):

```json
{
  "inputs": [
    { "type": "promptString", "id": "litellm-key", "description": "LiteLLM API key (sk-...)", "password": true }
  ],
  "servers": {
    "openshift": {
      "type": "http",
      "url": "https://litellm.example.internal/mcp",
      "headers": { "x-litellm-api-key": "Bearer ${input:litellm-key}" }
    }
  }
}
```

VS Code dokümanı bu `servers` biçimini "Local harness" olarak eski sayıyor ve Şubat 2027'de kaldırılacağını söylüyor. Yeni kurulumlarda (a) yolunu tercih edin.

Kullanım:

- Chat panelinde **Agent** modunu seçin. **Tools** düğmesinden `openshift` araçlarının açık olduğunu görün; istemediğiniz aracı (örneğin `pods_log`) oradan kapatabilirsiniz.
- Sunucuyu yönetmek için **"MCP: List Servers"** komutunu kullanın: Start, Restart, Show Output.

Araç sayısı sınırı: VS Code istek başına en çok 128 aracı kabul eder. 5 küme × 12 araç = 60 olduğu için sığar.

### JetBrains ve Visual Studio

- **JetBrains (IntelliJ, PyCharm …):** Copilot Chat → Agent → "Add MCP Tools" ile `mcp.json` açılır. Biçimi şöyle:

  ```json
  {"servers": {"openshift": {"url": "https://litellm.example.internal/mcp",
                             "requestInit": {"headers": {"x-litellm-api-key": "Bearer sk-..."}}}}}
  ```

  Ortam değişkeni desteği belgelenmediği için anahtar dosyaya açık yazılır; dosyayı paylaşmayın.
- **Visual Studio 2022 (17.14+):** `.mcp.json` dosyasında `servers` → `type: "http"`, `url`, `headers` alanları kullanılır. Biçimi VS Code'un (b) yoluyla aynıdır.

> JetBrains ve Visual Studio biçimleri GitHub dokümanından alındı, burada denenmedi.

### TLS

- **Copilot CLI:** İşletim sisteminin sertifika deposuna güvenir (macOS Keychain, Windows sertifika deposu). Kurum CA'sı depoda değilse `export NODE_EXTRA_CA_CERTS=/path/kurum-ca.pem` kullanın.
- **Proxy:** Kurum proxy'si varsa `HTTPS_PROXY` ve `NO_PROXY` değişkenleri geçerlidir. İç LiteLLM adresini `NO_PROXY` listesine eklemek gerekebilir.

## Parametreler

[deploy/mlops-mcp.template.yaml](deploy/mlops-mcp.template.yaml):

| Parametre | Varsayılan | Açıklama |
|---|---|---|
| `CLUSTER_NAME` | **zorunlu** | Kısa küme adı. Pod label'ına ve sunucunun modele verdiği talimata yazılır. |
| `NAMESPACE` | `mlops-mcp` | Kurulum namespace'i. Önce `oc new-project` ile oluşturun. |
| `NAME` | `mlops-mcp` | Tüm nesnelerin taban adı. Aynı namespace'te ikinci kurulum gerekirse değiştirin. |
| `IMAGE` | `quay.io/containers/kubernetes_mcp_server@sha256:2435ff…83e0` | v0.2.0, digest ile sabit. Kapalı ağda iç registry yolu yazılır. |
| `LITELLM_NAMESPACE` | `litellm` | Aynı kümedeki LiteLLM namespace'i (NetworkPolicy içeri alır). |
| `TOOLSETS` | `"core"` | Açık toolset'ler. Metrikler için `"core", "observability/metrics"` (bkz. [Metrikler](#metrikler-thanos)). |
| `PROMETHEUS_URL` | `https://thanos-querier.openshift-monitoring.svc:9091` | Metrik sorgularının gideceği Thanos/Prometheus adresi. |
| `ALERTMANAGER_URL` | boş | `get_alerts`/`get_silences` için. Boşsa bu iki araç kullanılmaz. |
| `METRICS_GUARDRAILS` | `all` | PromQL kontrolleri. Yalnız Thanos `status/tsdb` ucunu desteklemiyorsa `!tsdb` yapın. |
| `METRICS_MAX_METRIC_CARDINALITY` | `20000` | Bundan fazla seriye sahip metrik sorgulanamaz. |
| `METRICS_MAX_LABEL_CARDINALITY` | `500` | Bundan fazla değeri olan label'da geniş regex kullanılamaz. |
| `DISABLED_TOOLS` | `"nodes_log", "nodes_stats_summary", "get_alerts", "get_silences", "get_series"` | Ek gizlenecek araçlar. Örnek: logları kapatmak için `"pods_log"` ekleyin. |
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

Parametre değerleri `config.toml` içine doğrudan yazılır. Değerlere çift tırnak (`"`) ya da satır sonu koymayın. `DISABLED_TOOLS`, `TOOLSETS` ve `EXTRA_DENIED_RESOURCES` bunun istisnası; onların biçimi yukarıda anlatıldığı gibi. Kritik anahtarlar (`read_only`, `require_oauth`, `denied_resources`) parametreyle ezilmeye çalışılırsa sunucu başlamaz. Yine de uygulamadan önce oluşan ayarı kontrol edin:

```bash
oc process -f deploy/mlops-mcp.template.yaml --param-file=deploy/params/<küme>.env --ignore-unknown-parameters \
  -o jsonpath='{.items[?(@.kind=="ConfigMap")].data.config\.toml}'
```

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
| `toolsets` | `TOOLSETS` (varsayılan `["core"]`) | Yalnız pod/kaynak/event/node araçları; isteğe bağlı `observability/metrics`. |
| `read_only` | `true` | Yalnız `readOnlyHint=true` araçlar kaydedilir. |
| `disabled_tools` | `nodes_log`, `nodes_stats_summary`, `get_alerts`, `get_silences` | `nodes/proxy` gerektiren araçlar ve Alertmanager adresi olmadan çalışmayan araçlar. |
| `[toolset_configs."observability/metrics"]` | `auth_mode = "header"`, `prometheus_url`, `alertmanager_url`, `guardrails`, `max_metric_cardinality`, `max_label_cardinality` | Yalnız metrik toolset'i açıkken kullanılır. Thanos'a çağıranın token'ıyla gidilir, pahalı sorgular reddedilir. |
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
./test/kind/litellm-incluster.sh   # isteğe bağlı: mlops-apps içinde LiteLLM + deploy/litellm/apply.sh
python3 test/e2e.py     # 261 kontrol (+1: --llm)
```

`e2e.py` neleri kontrol eder:

- Token olmadan, boş token ile ve sahte token ile istekler reddedilir.
- Yazan 11 aracın hiçbiri çağrılamaz; bu, **cluster-admin token'ıyla gelen istek için de** geçerli. Susturma araçları da bunlara dahil.
- Secret ve ConfigMap okuması reddedilir, değerleri hiçbir çıktıda görünmez.
- Okuma araçları sahte veride doğru sonuç döner: pod, log, event, node ve `deploy/extra` ile açılan özel bir kaynak (CRD).
- Reader kimliği 24 `can-i` sorgusundan geçer. Örneğin `exec`, `portforward`, `nodes/proxy`, `serviceaccounts/token`, `impersonate`, ConfigMap, Route ve BuildConfig yetkileri yok.
- Başka namespace'teki bir pod MCP portuna erişemez (NetworkPolicy).
- Metrikler (`ocp-prod`): Test ortamında Thanos'un yerine kube-rbac-proxy arkasında bir Prometheus ve sahte model metrikleri var.
  - Reader token'ıyla PromQL çalışır.
  - `cluster-monitoring-view` yetkisi olmayan token 403 alır.
  - Sahte token reddedilir.
  - Güvenlik sınırları (guardrails) her şeyi tarayan sorguları reddeder.
  - Metrik toolset'i kapalı kümelerde (`ocp-uat`, `ocp-dev`) metrik araçları görünmez.
- `mlops-apps` içindeki LiteLLM üzerinden (`deploy/litellm/apply.sh` ile bağlanmış, Copilot'un kullandığı `/mcp` ucu):
  - 3 kümenin 42 aracı önekli görünür (`ocp_prod-pods_log` …), her kümeye çağrı gider. PromQL sorgusu da LiteLLM üzerinden çalışır.
  - Secret reddedilir, LiteLLM anahtarı olmayan istek reddedilir.
- Her iki LiteLLM'de: İstemci `x-mcp-…-authorization` gibi başlıklarla admin token'ı gönderse bile kümeye reader kimliği gider (5 başlık × 2 LiteLLM).
- Docker'daki LiteLLM üzerinden:
  - 3 küme görünür, yalnız okuma araçları.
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

> [!WARNING]
> **1. Token'lar `mlops-apps` namespace'inde duruyor. Asıl risk bu.**
>
> Küme token'ları `mlops-apps` içindeki `mlops-mcp-tokens` Secret'ında. Bu namespace'te Secret okuma yetkisi olan herkes token'ları alıp MCP'yi doğrudan kullanabilir. Örneğin `edit` rolüne sahip bir geliştirici bunu yapabilir.
>
> Token yalnız okuyabildiği için hiçbir şeyi değiştiremez. Ama reader rolünün okuyabildiği her şeyi **tüm kümelerde** okuyabilir. Kimlerin Secret okuyabildiğini kontrol edin:
>
> ```bash
> oc -n mlops-apps policy who-can get secrets
> ```
>
> Listede ekip dışından kişi veya ServiceAccount varsa en temiz çözüm, LiteLLM'i yalnız MLOps ekibinin erişebildiği ayrı bir namespace'e taşımaktır. Bu durumda `deploy/litellm/apply.sh` komutunu `NAMESPACE=<yeni-namespace>` ile çalıştırın.
>
> **2. NetworkPolicy `mlops-apps` namespace'inin tamamını içeri alıyor.**
>
> MCP pod'unun NetworkPolicy'si, router'a ek olarak `LITELLM_NAMESPACE` (varsayılan `mlops-apps`) içindeki **her pod'u** içeri alıyor. Bu namespace'te LiteLLM dışında başka uygulamalar da çalışıyor.
>
> Bu uygulamalar token olmadan yalnız 401 alır, yani veri sızmaz. Ama gereksiz bir kapı açık kalıyor. LiteLLM her kümeye Route üzerinden gittiği için bu kurala gerek yok; pod'a yalnız router'ın ulaşması yeterli.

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
| `Authentication failed - check cluster credentials` | Token'ın süresi dolmuş veya token başka kümeye ait. Yeni token'ı `tokens.env` dosyasına yazıp `apply.sh` komutunu çalıştırın. |
| `apply.sh`: `empty token(s)` / `needs MCP_TOKEN_…` | `tokens.env` dosyasında boş satır var veya `mcp_servers.yaml` dosyasının istediği değişken eksik. |
| LiteLLM açılışta `Included file not found` | `include:` satırı eklenmiş ama `apply.sh` henüz çalışmamış (volume yok). Betiği çalıştırın. |
| Copilot CLI: `Third-party MCP servers are disabled by your organization's Copilot policy` | Organizasyon yöneticisi "MCP servers in Copilot" politikasını açmalı. |
| Copilot `/mcp list`: `failed` | `LITELLM_KEY` tanımlı değil, anahtarın MCP yetkisi yok, ya da kurum CA'sı güvenilir değil (`NODE_EXTRA_CA_CERTS`). Ayrıntı: `copilot --log-level debug`. |
| Pod başlamıyor: `unknown flag` / `unknown key` | v0.2.0 yalnız TOML okur, CLI bayrağı kabul etmez. Bilinmeyen TOML anahtarında da başlamaz. |
| `pods_top` / `nodes_top` hata | Kümede metrics API yok veya `metrics.k8s.io` yetkisi eksik. |

## Güncelleme

1. Upstream release notlarını ve [docs/configuration-changes.md](https://github.com/containers/kubernetes-mcp-server/blob/main/docs/configuration-changes.md) dosyasını okuyun. TOML anahtarları sürümler arasında değişebilir.
2. Yeni digest'i alın: `docker buildx imagetools inspect quay.io/containers/kubernetes_mcp_server:vX.Y.Z`.
3. Testleri kind üzerinde yeni `IMAGE` ile çalıştırın. `python3 test/e2e.py` yeni bir araç görürse "only read tools are registered" kontrolü düşer; yeni aracı değerlendirin.
4. Gerekirse `allowed_tools` listesini güncelleyin, sonra kümelere sırayla uygulayın.
