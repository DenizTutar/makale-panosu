# Makale Panosu

Seçtiğin alanlardaki yeni bilimsel makaleleri tek bir sayfada toplar. Toplama her gün bir kez GitHub
Actions üzerinde çalışır. Sayfa GitHub Pages'te durur ve linke girdiğinde güncel listeyi görürsün.

- Makaleler yalnızca kaynakların resmî API'lerinden gelir: **arXiv**, **bioRxiv** ve **Hugging Face Daily
  Papers**. Yapay zekâ ya da LLM ile makale aranmaz.
- Hugging Face'ten gelen her makale, panoya girmeden önce arXiv API'sinde doğrulanır.
- Her makale kendi özet sayfasına ve PDF'ine link verir.
- Bir kaynak hata verirse eski veri silinmez, çalıştırma kırmızı görünür ve GitHub sana e-posta atar.
  Sayfanın üstünde de uyarı çıkar.

## Nasıl çalışır

```
GitHub Actions (günde bir, 04:17 UTC)
  └─ python -m collector      config.yaml'daki alanlar için kaynakları tarar
       └─ data/papers.json    son 30 günün makaleleri ve her kaynağın son başarılı tarama zamanı
            └─ index.html     GitHub Pages'te bu dosyayı okuyup gösterir
```

- **Boşluk kapatma:** Her alan için "son başarılı taramadan" `lookback_days` (10) gün geriye bakılır.
  Bir gün çalışmazsa ertesi gün o boşluk da taranır. Bu pay, arXiv'de birkaç gün gecikmeyle çıkan
  makaleleri de yakalar. Aynı makale iki kez gelirse tek kayıt kalır.
- **Tekilleştirme:** arXiv kimliğine (sürüm eki olmadan) ya da bioRxiv DOI'sine göre yapılır. v2, v3
  ayrı makale sayılmaz. Birden fazla alana uyan makale bir kez görünür ve tüm alanlarla etiketlenir.
- **Sayfalama:** Kaynak tek yanıtta dönebildiğinden fazla sonuç bildirirse tüm sayfalar çekilir. Bildirilen
  sayı ile gelen sayı tutmazsa sonuçlar sessizce kesilmez, o kaynak başarısız sayılır.
- **Hata:** Bir kaynak hata verirse ya da 10 günlük aralıkta hiç kayıt dönmezse (bu kaynaklar için bu ancak
  bozulma demektir) o kaynağın eski verisi korunur. Diğer kaynakların verisi kaydedilir ve script 1 koduyla
  çıkar.
- **Popüler makaleler:** "Yapay zekâ" ve "Derin öğrenme" alanları Hugging Face Daily Papers'tan gelir. Burada
  topluluğun oyladığı makaleler (günde ~20) var ve oy sayısı ▲ ile gösterilir. arXiv indirme sayısı
  yayınlamadığı için "en çok okunan" bilgisini veren resmî bir API yok. Diğer alanlarda popülerlik ölçüsü
  olmadığından kategori ve anahtar kelimeye uyan tüm yeni makaleler gelir.

## Kurulum (adım adım)

GitHub hesabın yoksa önce <https://github.com/signup> adresinden ücretsiz hesap aç.

### 1. Repoyu oluştur

1. GitHub'da sağ üstteki **+** → **New repository**.
2. **Repository name:** `makale-panosu` (başka bir ad da olur; sayfa adresi buna göre değişir).
3. **Public** seç. Ücretsiz planda GitHub Pages yalnızca herkese açık repolarda çalışır: GitHub'ın plan
   sayfasında Free için "GitHub Pages in public repositories" yazar, özel repoda Pages için ücretli plan
   gerekir. Repoda kişisel bilgi yok, yalnızca makale listesi ve ayarlar var.
4. README, .gitignore ya da lisans ekleme kutularını **boş bırak** → **Create repository**.

### 2. Dosyaları yükle

**Kolay yol (tarayıcıdan):** Yeni repo sayfasında **uploading an existing file** linkine tıkla. Bu klasördeki
her şeyi sürükle-bırak yap: `.github` klasörü de dahil olmalı. Windows'ta gizli görünüyorsa Gezgin'de
*Görünüm → Gizli öğeler*'i aç. Ardından **Commit changes**'e bas.

**Git biliyorsan:**

```powershell
git remote add origin https://github.com/KULLANICI_ADIN/makale-panosu.git
git push -u origin main
```

### 3. GitHub Pages'i aç

1. Repoda **Settings** → soldaki menüden **Pages**.
2. **Build and deployment → Source** kısmında **GitHub Actions**'ı seç. "Deploy from a branch" seçme:
   GitHub, workflow'un yaptığı commit'lerle Pages'i yeniden derlemiyor.

### 4. Actions izinleri

1. **Settings** → **Actions** → **General**.
2. **Actions permissions:** "Allow all actions and reusable workflows" seçili olsun.
3. **Workflow permissions:** "Read and write permissions" seç → **Save**. Workflow dosyası gereken
   izinleri (`contents: write`, `pages: write`) ayrıca kendisi de istiyor; bu ayar, onu engelleyen bir
   varsayılan kalmasın diye.

### 5. İlk çalıştırmayı elle başlat

1. Repoda **Actions** sekmesi. "Workflows aren't being run on this repository" gibi bir uyarı görürsen
   **I understand… enable them**'e bas.
2. Soldan **Makaleleri topla ve yayınla** → sağda **Run workflow** → **Run workflow**.
3. İlk çalıştırma son 30 günü çektiği için 5–10 dakika sürer. Sonraki günlerde daha kısa sürer.
4. Bitince yeşil tik görmelisin. Sayfan şu adreste açılır:
   `https://KULLANICI_ADIN.github.io/makale-panosu/`
   Adres **Settings → Pages**'te de yazar.

Bundan sonra her gün 04:17 UTC'de (07:17 Türkiye saati) kendiliğinden çalışır. GitHub yoğunken
zamanlanmış işler biraz gecikebilir. Sayfa, bir kaynağın son başarılı taraması 26 saatten eskiyse
uyarı gösterir (`stale_after_hours`).

### Bir çalıştırma kırmızı olursa

GitHub sana e-posta atar. **Actions** sekmesinde kırmızı çalıştırmayı aç → **collect** → **Topla** adımı.
`HATA` ile başlayan satır hangi alan ve kaynağın, neden başarısız olduğunu söyler. Eski veri korunur.
Kaynak geçici olarak çöktüyse ertesi gün kendiliğinden düzelir ve aradaki günler de taranır.

**60 gün kuralı:** GitHub, herkese açık repolarda 60 gün boyunca hiçbir etkinlik olmazsa zamanlanmış
işleri kapatır. Workflow her gün veri commit'i attığı için bunun olmaması beklenir, ama GitHub'ın
belgeleri neyin etkinlik sayıldığını açıkça yazmıyor. Kapanırsa e-posta gelir. Açmak için Actions
sekmesinde workflow'u seç ve **Enable workflow**'a bas.

## Alan ekleme ve çıkarma

Tüm ayarlar `config.yaml` içinde. GitHub'da dosyayı aç → kalem simgesi (**Edit**) → değiştir →
**Commit changes**. Kayıttan sonra toplama kendiliğinden yeniden çalışır ve sayfa güncellenir.

**Alan eklemek** için `fields:` altına yeni bir blok yaz. Girintiler boşlukla yapılmalı, sekme kullanma:

```yaml
  - name: Doğal dil işleme
    arxiv:
      categories: [cs.CL]
    include: [Turkish, low-resource]   # isteğe bağlı: başlıkta ya da özette biri geçmeli
    exclude: [survey]                  # isteğe bağlı: biri geçerse atılır
```

- arXiv kategori kodları: <https://arxiv.org/category_taxonomy>. Joker (`math.*`) kabul edilmez,
  çünkü arXiv belgelerinde tanımlı değil. Alt kategorileri tek tek yaz.
- bioRxiv için `biorxiv: {}` (hepsi) ya da `biorxiv: {categories: [genomics, neuroscience]}`.
- Popüler yapay zekâ makaleleri için `huggingface: {}`. Belirli arXiv kategorileriyle sınırlamak için
  `huggingface: {categories: [cs.CV]}`. En az belli sayıda oy alanlar için `min_upvotes: 10` ekle.
  Şu anki ayarda iki YZ alanı da en az 10 oy istiyor; bu, son 30 günde 749 makaleyi 374'e indiriyordu.
  Oylar birkaç gün içinde artar. Eşiği sonradan geçen makale de `lookback_days` içinde yakalanır.
- Kelimeler büyük/küçük harfe duyarsızdır ve kelime başından eşleşir: `transformer`, "Transformers"ı
  yakalar ama "reformer"ı yakalamaz.
- Yeni ya da değiştirilmiş bir alan için son 30 gün baştan taranır.

**Alan çıkarmak** için bloğu sil. O alana ait makaleler bir sonraki çalıştırmada panodan kalkar.
Başka bir alana da uyan makaleler kalır.

**Çok geniş alanlar:** Örneğin bütün `cs.*` günde 600'den fazla makale demek. Hem okunmaz hem de veri
dosyası şişer. Böyle bir alanı alt kategori ya da anahtar kelimeyle daralt. Kategorileri ayrı alanlara
bölmek de işe yarar: makale sayısı değişmez ama sayfada her birini ayrı süzebilirsin. Bilgisayar bilimi
bu yüzden yazılım mühendisliği, programlama dilleri ve insan-bilgisayar etkileşimi olarak üçe bölündü.

## Yerelde çalıştırma ve test

Python 3.10 veya üstü gerekir.

```powershell
pip install -r requirements.txt
```

```powershell
python -m collector --dry-run
```

`--dry-run` gerçek API'lere bağlanır ve özet basar, ama dosya yazmaz. `--dry-run` olmadan çalıştırırsan
`data/papers.json` güncellenir. Çıkış kodları: `0` her şey yolunda, `1` en az bir kaynak başarısız (diğerleri
kaydedildi), `2` ayar ya da veri dosyası okunamadı (hiçbir şey yazılmadı).

```powershell
python -m unittest discover -s tests -t .
```

Testler, `tests/fixtures/` altında kaydedilmiş gerçek API yanıtlarıyla çalışır ve internet gerektirmez.

Sayfayı yerelde görmek için:

```powershell
python -m http.server 8000
```

Sonra tarayıcıda <http://localhost:8000> aç. `index.html`'yi doğrudan dosya olarak açarsan tarayıcı
veri dosyasını yüklemez.

Bir kaynağın bozulduğu durumu denemek için adresini geçersiz yap:

```powershell
$env:ARXIV_API_URL = "https://export.arxiv.org/api/yok"; python -m collector; Remove-Item Env:ARXIV_API_URL
```

Bu durumda çıkış kodu 1 olur ve arXiv makaleleri dosyada kalır.

## Dosyalar

| Dosya | Ne işe yarar |
|---|---|
| `config.yaml` | Alanlar ve ayarlar |
| `collector/sources.py` | Her kaynak için ayrı bir fonksiyon; hepsi aynı biçimde makale listesi döndürür |
| `collector/core.py` | Eşleştirme, tekilleştirme, birleştirme, eski kayıtları düşürme |
| `collector/http.py` | İstek aralıkları (arXiv: 3 saniyede bir istek, tek bağlantı) ve yeniden denemeler |
| `data/papers.json` | Toplanan veri (workflow günceller) |
| `index.html` | Pano |
| `.github/workflows/collect.yml` | Günlük toplama ve Pages yayını |

## Kaynak kuralları

- **arXiv API:** En fazla 3 saniyede bir istek, aynı anda tek bağlantı, istek başına en fazla 2000 sonuç.
  Bir sorgu en fazla 30.000 sonuç döndürebilir; daha fazlası olursa script kesmek yerine hata verir.
  <https://info.arxiv.org/help/api/tou.html>
- **bioRxiv API:** Anahtar gerekmez ve her çağrıda 30 kayıt döner. Revizyonlar (v2+) kendi tarihleriyle
  listelendiği için yalnızca 1. sürümler yeni makale sayılır. <https://api.biorxiv.org/>
- **Hugging Face Daily Papers:** Anahtar gerekmez. Anonim kullanımda 5 dakikada 500 istek sınırı var;
  günlük toplama bunun çok altında kalır.
- **OpenAlex** (tarih, coğrafya gibi arXiv dışı alanlar için) şimdilik yok. Eklenirse ücretsiz bir API
  anahtarı gerekir. Anahtar repoya yazılmaz: **Settings → Secrets and variables → Actions → New repository
  secret** ile eklenir ve workflow'da `${{ secrets.OPENALEX_API_KEY }}` olarak okunur.
