# KnowledgeCore AI

## 0.1.0 — yayın öncesi taslak

Üç mağazada dört dilde soru sorabilir, yanıtın dayandığı metni açabilir ve kaynak yetersizse
uyarı görebilirsiniz. Yerel sohbette rol değiştirmek konuşmayı temizler. Salt okunur MCP araçları
belgeleri arar ve sayfalar. CommerceFlow'un ayrı çalışan entegrasyonu, doğrulanmış iade ve kargo
yönlendirmelerini insan onayına sunulan taslaklara ekler.

### Kapsam ve uyumluluk

- Karşılaştırma noktası `gun-34`. Mevcut Python paketi 0.0.1'den 0.1.0'a geçiyor.
  İlk kullanıcı özellikleri için ikincil sürüm artışı önerildi. Hedef etiket `v0.1.0`.
  HTTP sözleşmesinin 1.0.0 sürümü ayrı tutuluyor.
- Eski CLI için kaldırılan bir komut saptanmadı. 0003 ile doğrudan SQL kullanan hesapların
  görünürlüğü değişir. [Okuyucu hesabı ve JWT kurulumu](docs/architecture.md#access-control-in-the-database)
  tamamlanmadan aramayı açmayın. Yetkisiz veya bağlamsız okuyucu sıfır satır görmelidir.
- Python'a PyJWT, FastAPI, Uvicorn, OpenTelemetry SDK ve MCP eklendi. Yanıt üretimi için
  `rerank` ekini, mMARCO dosyalarını ve yerel bge-m3 ile qwen3:1.7b modellerini kurun.
  Web istemcisi Next.js ve React kullanır. Python wheel dışında migrations, corpus, corpus_src
  ve web dizinlerini aynı Git revizyonundan alın.

### Değerlendirme ve yayın kararı

**Canlı yayın beklemede.** Yerel sonuçlar çalışma klasörüne aittir. Adayın tüm dosyaları
henüz commit edilmedi. Aday SHA için CI sonucu, canlı yapılandırma ve geri dönüş provası eksik.

| Kontrol | Sonuç |
|---|---|
| Yerel testler | 253 genel ve 29 PostgreSQL testi geçti. 47 belge, 169 vektör doğrulandı. |
| Web | npm ci, lint ve üretim derlemesi geçti. ESLint 10 eş bağımlılık uyarıları var. |
| Paket | pip check ve wheel derlemesi geçti. Web kilidi kuruldu. Python kilit dosyası yok. |
| Gizli bilgiler | Git kapsamındaki ve yeni dosyalarda sınırlı anahtar deseni taraması temiz. Yayın öncesi son farkı yeniden inceleyin. |
| Vektör arama | 40 soru, 24 cevaplanabilir. Recall@5 0,9583 ve MRR@5 0,8542. kc-021 eksik kaldı. Arama p50 47,8 ms ve p95 69,8 ms. |
| Yetki | 7 yetkisiz soruda 35 aday arasında kapsam dışı parça görülmedi. |
| [Önceki otomatik değerlendirme](docs/golden-set.md#day-42-development-results-uncalibrated) | 16 cevabın 6'sında bütün iddialar desteklendi. 20 bağımsız insan incelemesi bekliyor. |
| [Önceki uçtan uca ölçüm](docs/architecture.md#ask-measurements) | Önbellek isabetsiz p95 11,81 sn, isabetli p95 3,47 sn. İlk değer önerilen 10 sn hedefini aşıyor. |
| [CommerceFlow](docs/architecture.md#integration-with-commerceflow) | 30 taslakta kaynaklı taslak sayısı 0'dan 8'e çıktı. Ayrı depodaki değişiklikler ayrıca sürümlenecek. |

### İki dakikalık yerel demo

[Kurulumdan](README.md#local-chat-demo) sonra sentetik verilerle aşağıdaki akışı izleyin.
Bu bir çekim planıdır. Her adımda gerçek sonucu gösterin.

| Süre | Gösterim |
|---|---|
| 0–30 sn | Oakline müşteri rolünde “How many days do I have to return something I bought?” sorusunu sorun. |
| 30–60 sn | Yanıt geldiyse kaynak etiketini açın ve iade politikasındaki teslim tarihini karşılaştırın. |
| 60–90 sn | Müşteri olarak “How much goodwill credit can your support team give me?” diye sorun. Özel tutar görünürse demoyu durdurun. |
| 90–120 sn | Destek rolüne geçin. Konuşmanın temizlendiğini gösterin ve kc-005 sorusunu sorun. Kanıt yetersizse uyarıyı gösterin. |

### Yayın ve geri dönüş planı

1. Bekleyen dosyaları inceleyin. İnsan değerlendirmesini ve düşük kaynak desteğinin incelemesini
   tamamlayın. Aday commit üzerinde CI, web derlemesi ve izole gecikme ölçümünü tekrarlayın.
2. Hedef ortamı ve sorumluyu belirleyin. Yedekten dönüşü ayrı bir veritabanında prova edin.
   0003 küme genelinde rol ve zorunlu RLS oluşturur. Hazır bir ters migration yok.
   Onaydan sonra bakım hesabıyla eksik migration'ları uygulayın ve kısıtlı hesapla izolasyonu doğrulayın.
3. API'yi özel ağda başlatın. KC_READER_DATABASE_URL ve KC_JWT_SECRET değerlerini gizli
   yapılandırmadan verin. Bakım hesabını genel sorgu servisine vermeyin. KC_LOCAL_DEMO kapalı
   kalsın. KC_TRACE=1 ile izleri etkinleştirin. Yerel rol seçiciyi ve demo anahtarlarını
   dışarı açmayın. [Müşteri demosunu](README.md#customer-only-deployment-candidate)
   önce özel test grubunda doğrulayın.
4. İlk olarak özel test grubuna açın. Yetkisiz istekte 401, geçerli istekte kaynaklı yanıt
   veya yetersiz kanıt ve mağazalar arasında sıfır sızıntı bekleyin. İlk 30 dakika boyunca
   her 5 dakikada HTTP 5xx, SSE hata olayı, p95, önbellek ve kanıtsız yanıtları inceleyin.
   Önerilen eşikler en az 100 geçerli istekte %1 üzeri servis hatası veya iki ardışık
   pencerede p95 gecikmesinin 10 saniyeyi aşmasıdır. Az trafikte otomatik yaygınlaştırmayın.
5. Herhangi bir veri sızıntısında hemen erişimi kesin. Eşik aşılırsa yayılımı durdurun.
   İlk yayında eski HTTP servisi yok. Yeni rotayı kapatın ve aday süreci durdurun.
   Örneğin systemd üzerinde önceden `knowledgecore-candidate.service` adıyla kurulmuşsa
   `sudo systemctl stop knowledgecore-candidate.service` kullanın. Bu birim henüz kurulmadı.
   RLS'yi kaldırmayın. Gerekirse onaylı yedeği ayrı kümeye geri yükleyip izolasyonu yeniden sınayın.
6. Onaydan ve canlı demo bağlantısının doğrulanmasından sonra test edilen SHA'yı etiketleyin.
   Kaynak kodu gönderimi, etiket gönderimi ve yayın ayrı onaylı işlemlerdir.
