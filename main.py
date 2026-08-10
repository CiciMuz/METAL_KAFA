import requests
from playwright.sync_api import sync_playwright
from bs4 import BeautifulSoup
import time
import spotipy
from geopy.geocoders import Nominatim
from spotipy.oauth2 import SpotifyClientCredentials
from supabase import create_client, Client
import random
import cloudscraper
import re
from curl_cffi import requests as cffi_requests
import concurrent.futures
import httpx
from supabase import create_client, ClientOptions, Client
from youtubesearchpython import VideosSearch

ozel_httpx_istemcisi = httpx.Client(http2=False)

from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

import threading

db_kilit = threading.Lock()
konser_kilit = threading.Lock()

import os


TICKETMASTER_API_SECRET = os.environ.get("TICKETMASTER_API_SECRET")
LASTFM_API_SECRET = os.environ.get("LASTFM_API_SECRET")
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")


if not TICKETMASTER_API_SECRET or not SUPABASE_KEY:
    raise ValueError("Şifreler GitHub Environment'tan alınamadı.")

supabase: Client = create_client(
    SUPABASE_URL,
    SUPABASE_KEY,
    options=ClientOptions(
        postgrest_client_timeout=10,
        storage_client_timeout=10,
        httpx_client=ozel_httpx_istemcisi
    )
)

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

main_session = requests.Session()

# Baglanti koptugunda yeniden deneme yapilandirmasi:
retry_stratejisi = Retry(
    total=3,
    backoff_factor=1,
    status_forcelist=[429, 500, 502, 503, 504]
)
adapter = HTTPAdapter(max_retries=retry_stratejisi, pool_connections=10, pool_maxsize=10)
main_session.mount("http://", adapter)
main_session.mount("https://", adapter)

onaylanmis_sanatcilar = []
reddedilen_sanatcilar_onbellek = []
foto_onbellek = {}


# ----------------------------------------------------------------------------------------------------------------------------------------------------------

def random_waiting_generator():
    return random.uniform(10,20)


def gecmis_konserleri_sil():
    from datetime import datetime

    bugun = datetime.today().strftime('%Y-%m-%d')
    print(f"Eski konserler aranıyor... Hedef Tarih: {bugun}")

    try:
        sayim_konser_once = supabase.table('concerts').select('*', count='exact').execute().count
        sayim_bilet_once = supabase.table('ticket_urls').select('*', count='exact').execute().count

        print(f"\nİŞLEM ÖNCESİ VERİTABANI DURUMU:")
        print(f"  - Toplam Konser Sayısı: {sayim_konser_once}")
        print(f"  - Toplam Bilet URL Sayısı: {sayim_bilet_once}")
        print("-" * 50)

        gecmis_konserler = supabase.table('concerts').select('id').lt('date', bugun).execute()
        gecmis_ids = [konser['id'] for konser in gecmis_konserler.data]

        if gecmis_ids:
            print(f"{len(gecmis_ids)} adet geçmiş konser tespit edildi.")

            supabase.table('ticket_urls').delete().in_('concert_id', gecmis_ids).execute()
            print("Eski bilet URL'leri ticket_urls tablosundan silindi.")

            supabase.table('concerts').delete().in_('id', gecmis_ids).execute()
            print("Geçmiş konserler concerts tablosundan silindi.")
        else:
            print("Tarihi geçmiş konserler bulunmadı.")

        print("-" * 50)
        sayim_konser_sonra = supabase.table('concerts').select('*', count='exact').execute().count
        sayim_bilet_sonra = supabase.table('ticket_urls').select('*', count='exact').execute().count

        print(f"İŞLEM SONRASI DURUM:")
        print(f"  Kalan Konser Sayısı: {sayim_konser_sonra} (Silinen: {sayim_konser_once - sayim_konser_sonra})")
        print(f"  Kalan Bilet URL Sayısı: {sayim_bilet_sonra} (Silinen: {sayim_bilet_once - sayim_bilet_sonra})")
        print("=" * 60)

    except Exception as e:
        print(f"Geçmiş konserleri silme işlemi sırasında hata oluştu: {e}")


def hafizayi_tazele():
    """
    Supabase'deki groups_cache tablosunu çekip yerel listeleri doldurur.
    """
    global onaylanmis_sanatcilar, reddedilen_sanatcilar_onbellek
    print("Sanatçı önbelleği yükleniyor...")

    try:
        cevap = supabase.table('groups_cache').select('group_name, true_if_approved').execute()

        if cevap.data:
            for kayit in cevap.data:
                isim = kayit['group_name']
                if kayit['true_if_approved']:
                    onaylanmis_sanatcilar.append(isim)
                else:
                    reddedilen_sanatcilar_onbellek.append(isim)

            print(
                f"Önbellek yüklendi: {len(onaylanmis_sanatcilar)} onaylı, {len(reddedilen_sanatcilar_onbellek)} reddedilen.")
        else:
            print("Önbellek boş.")

    except Exception as e:
        print(f"Önbellek alınırken hata oluştu: {e}")


def isim_formatla(isim):
    if not isim or isim == "None": return "Bilinmeyen Sanatçı"
    isim = isim.replace("İ", "i")
    turkce_karakter_haritasi = str.maketrans("çğıöşüÇĞIÖŞÜ", "cgiosuCGIOSU")
    return isim.translate(turkce_karakter_haritasi).strip().title()


def sanatci_bilgilerini_getir(sanatci_adi):
    import re

    detaylar = {
        "aciklama": "Bu sanatçı için henüz bir biyografi girilmedi.",
        "gorsel": None,
        "populer_sarki": None,
        "sarki_url": None,
        "etiketler": []
    }

    muzik_kelimeleri = ["müzik", "grup", "albüm", "şarkı", "sanatçı", "rock", "metal", "band", "music", "vokal",
                        "gitar", "konser"]
    wiki_basarili = False

    try:
        wiki_params = {
            "action": "query", "format": "json", "prop": "extracts|pageimages",
            "exintro": True, "explaintext": True, "titles": sanatci_adi,
            "pithumbsize": 1000, "redirects": 1
        }

        w_cevap = main_session.get("https://tr.wikipedia.org/w/api.php", params=wiki_params, headers=headers, timeout=8)
        sayfa_id = "-1"
        wiki_metin = ""

        if w_cevap.status_code == 200:
            w_data = w_cevap.json()
            sayfalar = w_data.get("query", {}).get("pages", {})
            sayfa_id = next(iter(sayfalar))
            if sayfa_id != "-1":
                wiki_metin = sayfalar[sayfa_id].get("extract", "")

        # Wikipedia uzerinde muzik anahtar kelimeleri icerip icermediginin kontrolu
        if sayfa_id != "-1" and any(k in wiki_metin.lower() for k in muzik_kelimeleri):
            detaylar["aciklama"] = wiki_metin
            detaylar["gorsel"] = sayfalar[sayfa_id].get("thumbnail", {}).get("source")
            wiki_basarili = True
        else:
            if sayfa_id != "-1":
                print(f"Uyarı: '{sanatci_adi}' için farklı bir sayfa bulundu. Alternatif aramalar deneniyor...")

            # Alternatif arama: "(müzik grubu)"
            wiki_params["titles"] = f"{sanatci_adi} (müzik grubu)"
            w_cevap_tr_yedek = main_session.get("https://tr.wikipedia.org/w/api.php", params=wiki_params,
                                                headers=headers, timeout=8).json()
            sayfa_id_tr = next(iter(w_cevap_tr_yedek.get("query", {}).get("pages", {})))

            if sayfa_id_tr != "-1":
                detaylar["aciklama"] = w_cevap_tr_yedek["query"]["pages"][sayfa_id_tr].get("extract", "")
                detaylar["gorsel"] = w_cevap_tr_yedek["query"]["pages"][sayfa_id_tr].get("thumbnail", {}).get("source")
                wiki_basarili = True
            else:
                # Alternatif arama: "(band)"
                wiki_params["titles"] = f"{sanatci_adi} (band)"
                w_cevap_en = main_session.get("https://en.wikipedia.org/w/api.php", params=wiki_params, headers=headers,
                                              timeout=8).json()
                sayfa_id_en = next(iter(w_cevap_en.get("query", {}).get("pages", {})))

                if sayfa_id_en != "-1":
                    detaylar["aciklama"] = w_cevap_en["query"]["pages"][sayfa_id_en].get("extract", "")
                    detaylar["gorsel"] = w_cevap_en["query"]["pages"][sayfa_id_en].get("thumbnail", {}).get("source")
                    wiki_basarili = True

                # Ingilizce standart arama
                if not wiki_basarili:
                    wiki_params["titles"] = sanatci_adi
                    w_cevap_en_duz = main_session.get("https://en.wikipedia.org/w/api.php", params=wiki_params,
                                                      headers=headers, timeout=8).json()
                    sayfa_id_en_duz = next(iter(w_cevap_en_duz.get("query", {}).get("pages", {})))

                    if sayfa_id_en_duz != "-1":
                        en_duz_metin = w_cevap_en_duz["query"]["pages"][sayfa_id_en_duz].get("extract", "")
                        if any(k in en_duz_metin.lower() for k in muzik_kelimeleri):
                            detaylar["aciklama"] = en_duz_metin
                            detaylar["gorsel"] = w_cevap_en_duz["query"]["pages"][sayfa_id_en_duz].get("thumbnail",
                                                                                                       {}).get("source")
                            wiki_basarili = True

    except Exception as e:
        print(f"Wikipedia bağlantı hatası ({sanatci_adi}): {e}")

    # --- 2. LAST.FM ENTEGRASYONU (Etiketler ve Alternatif Biyografi) ---
    try:
        time.sleep(random_waiting_generator())
        lfm_base = "http://ws.audioscrobbler.com/2.0/"
        info_params = {
            "method": "artist.getinfo", "artist": sanatci_adi,
            "api_key": LASTFM_API_SECRET, "format": "json", "autocorrect": 1
        }
        i_cevap = main_session.get(lfm_base, params=info_params, headers=headers, timeout=8)

        if i_cevap.status_code == 200 and i_cevap.text.strip():
            i_data = i_cevap.json()
            artist_data = i_data.get("artist", {})

            # Etiket verilerinin cekilmesi
            tags = artist_data.get("tags", {}).get("tag", [])
            if isinstance(tags, dict): tags = [tags]
            detaylar["etiketler"] = [t.get("name", "").lower() for t in tags]

            # Wikipedia verisi yoksa Last.fm biyografisinin kullanilmasi
            if not wiki_basarili:
                lfm_bio = artist_data.get("bio", {}).get("summary", "")
                if lfm_bio:
                    temiz_bio = re.sub(r'<a.*?</a>', '', lfm_bio).strip()
                    if temiz_bio:
                        detaylar["aciklama"] = temiz_bio
                        print(f"Bilgi: Wikipedia verisi bulunamadı, Last.fm biyografisi kullanıldı: {sanatci_adi}")

    except Exception as e:
        pass

    try:
        # YouTube arama sorgusu
        arama_metni = f"{sanatci_adi} en popüler şarkısı"
        yt_arama = VideosSearch(arama_metni, limit=1)
        sonuc = yt_arama.result()

        if sonuc and "result" in sonuc and len(sonuc["result"]) > 0:
            ilk_video = sonuc["result"][0]
            detaylar["populer_sarki"] = ilk_video.get("title", "Bilinmeyen Şarkı")
            detaylar["sarki_url"] = ilk_video.get("link", "")
            print(f"Bilgi: YouTube verisi eklendi: {detaylar['populer_sarki']}")
        else:
            print(f"Uyarı: YouTube'da '{sanatci_adi}' için sonuç bulunamadı.")

    except Exception as e:
        print(f"YouTube arama hatası: {e}")

    return detaylar


def sanatci_veritabanina_ekle(sanatci_adi):
    if sanatci_adi.lower() == "canozan" or sanatci_adi.lower() == "can ozan":
        sanatci_adi = "Can Ozan"

    mevcut = supabase.table('groups').select('id').ilike('group_name', sanatci_adi).execute()

    if len(mevcut.data) > 0:
        return mevcut.data[0]['id']

    print(f"Bilgi: {sanatci_adi} veritabanına ekleniyor, detaylar toplanıyor...")
    sanatci_detaylari = sanatci_bilgilerini_getir(sanatci_adi)

    yeni_sanatci_verisi = {
        "group_name": sanatci_adi,
        "biography": sanatci_detaylari["aciklama"],
        "photo_url": sanatci_detaylari["gorsel"],
    }

    with db_kilit:
        try:
            grup_cevap = supabase.table('groups').insert(yeni_sanatci_verisi).execute()
            if not grup_cevap.data: return None
            grup_id = grup_cevap.data[0]['id']
            print(f"Başarılı: Yeni sanatçı veritabanına eklendi: {sanatci_adi}")

            for etiket in sanatci_detaylari["etiketler"]:
                genre_adi = etiket.title()
                mevcut_genre = supabase.table('genres').select('id').ilike('genre_name', genre_adi).execute()

                if len(mevcut_genre.data) > 0:
                    genre_id = mevcut_genre.data[0]['id']
                else:
                    yeni_genre = supabase.table('genres').insert({"genre_name": genre_adi}).execute()
                    genre_id = yeni_genre.data[0]['id']

                supabase.table('group_genres').insert({
                    "group_id": grup_id,
                    "genre_id": genre_id
                }).execute()

            return grup_id

        except Exception as e:
            print(f"Veritabanı ekleme işlemi sırasında hata oluştu: {e}")
            return None


def konser_kaydi_var_mi(sanatci_adi, tarih, sehir, kaynak):
    maksimum_deneme = 4

    for deneme in range(maksimum_deneme):
        try:
            time.sleep(random_waiting_generator())

            mevcut_konser = supabase.table('concerts').select('id').ilike('group_name', sanatci_adi).eq('date',
                                                                                                        tarih).eq(
                'city_id', sehir).execute()

            if len(mevcut_konser.data) > 0:
                konser_id = mevcut_konser.data[0]['id']
                if konser_id is None or konser_id == "":
                    konser_id = -1
                mevcut_bilet = supabase.table('ticket_urls').select('id').eq('concert_id', konser_id).ilike(
                    'source_name', kaynak).execute()

                if len(mevcut_bilet.data) > 0:
                    return True, konser_id, True
                else:
                    return True, konser_id, False
            else:
                return False, None, False

        except Exception as e:
            print(
                f"Sorgu Hatası: Bağlantı sorunu (Deneme {deneme + 1}/{maksimum_deneme}). 3 saniye bekleniyor... Hata: {e}")
            time.sleep(random_waiting_generator())

    print(f"Hata: Maksimum deneme sayısına ulaşıldı. '{sanatci_adi}' sorgusu atlanıyor.")
    return False, None, False


def konser_kaydet(plaka, tarih, saat, konser_adi, sanatci, mekan, yatay_resim, veri_kaynagi, konser_url, fiyat):
    if sanatci.lower() == "canozan" or sanatci.lower() == "can ozan":
        sanatci = "Can Ozan"

    if sanatci.lower() == "fatma turgut" or sanatci.lower() == "can temiz":
        if "model" in konser_adi.lower():
            sanatci = "model"

    tarih_str = str(tarih)
    tarih_bilgileri = tarih_str.split('/')
    sanatci = isim_formatla(sanatci)

    if len(tarih_bilgileri) != 3:
        print(f"Hata: '{sanatci}' konseri için geçersiz veya boş tarih formatı ({tarih_str}). İşlem iptal edildi.")
        return

    tarih_db = f"{tarih_bilgileri[2]}-{tarih_bilgileri[1]}-{tarih_bilgileri[0]}"

    grup_id = sanatci_veritabanina_ekle(sanatci)

    with konser_kilit:
        var_mi, konser_id, kopya = konser_kaydi_var_mi(sanatci, tarih_db, plaka, veri_kaynagi)

        if kopya:
            print("Bilgi: Aynı platformda kayıtlı aynı bilet bulundu, işlem atlanıyor.")
            return

        if not var_mi:
            yeni_konser = {
                "city_id": plaka,
                "date": tarih_db,
                "time": saat,
                "concert_name": konser_adi,
                "group_name": sanatci,
                "place_name": mekan,
                "vertical_photo_url": yatay_resim,
                "group_id": grup_id,
            }

            for deneme in range(5):
                try:
                    cevap = supabase.table('concerts').insert(yeni_konser).execute()
                    if len(cevap.data) > 0:
                        konser_id = cevap.data[0]['id']
                        print(f"Başarılı: Yeni konser veritabanına eklendi: {sanatci} - {mekan}")
                        break
                except Exception as e:
                    hata_mesaji = str(e).lower()
                    if "duplicate key value violates unique constraint" in hata_mesaji or "23505" in hata_mesaji:
                        print("Uyarı: Veritabanı benzersizlik kısıtlaması nedeniyle kayıt engellendi.")
                        return
                    else:
                        print(f"Konser ekleme hatası (Deneme {deneme + 1}/5): {e}")
                        time.sleep(random_waiting_generator())
            else:
                print(f"Hata: '{sanatci}' konseri sisteme kaydedilemedi.")
                return
        else:
            print(f"Bilgi: Konser kaydı mevcut: {sanatci} ({tarih_db}) - Yalnızca bilet bilgisi güncellenecek.")

        if konser_id is not None:
            yeni_bilet = {
                "concert_id": konser_id,
                "ticket_url": konser_url,
                "source_name": veri_kaynagi,
                "ticket_price": fiyat
            }

            for deneme in range(5):
                try:
                    supabase.table('ticket_urls').insert(yeni_bilet).execute()
                    print(f"Başarılı: Bilet URL eklendi: {veri_kaynagi} ({fiyat})")
                    break
                except Exception as e:
                    time.sleep(random_waiting_generator())


# ----------------------------------------------------------------------------------------------------------------------------------------------------------
beyaz_liste_rock_sanatcilari = [
    'Adamlar', 'Duman', 'Mor ve Ötesi', 'Athena', 'maNga', 'Pinhani', 'Kargo', 'Vega',
    'Malt', 'Flört', 'Kurban', 'Çilekeş', 'Hayko Cepkin', 'Şebnem Ferah', 'Teoman',
    'Haluk Levent', 'Ogün Sanlısoy', 'Bulutsuzluk Özlemi', 'Moğollar', 'Yüzyüzeyken Konuşuruz',
    'Büyük Ev Ablukada', 'Yaşlı Amca', 'Madrigal', 'Dolu Kadehi Ters Tut', 'Son Feci Bisiklet',
    'Yüksek Sadakat', 'Gece Yolcuları', 'Seksendört', 'Redd', 'Gripin', 'Zakkum', 'Kolpa',
    'Mavi Sakal', 'Kesmeşeker', 'Kıraç', 'Kurtalan Ekspres', 'Cem Karaca', 'Barış Manço',
    'Erkin Koray', 'Aylin Aslım', 'Barlas', 'Pilli Bebek', 'Zardanadam', 'Yavuz Çetin',
    'Gür Akad', 'Asım Can Gündüz', 'Pera', 'Kaset', 'Umut Kuzey', 'Can Bonomo', 'Fatma Turgut',
    'Model', 'Kendimden Hallice', 'İkiye On Kala', 'Yok Öyle Kararlı Şeyler', 'Sakin', 'Buz',
    'Mirkelam', 'Bülent Ortaçgil', 'Gökhan Türkmen', 'Pamela', 'Sena Şener',
    'Evdeki Saat', 'İkilem', 'Mavi Gri', 'Bağzıları', 'Dört x Dört', 'Ufuk Beydemir',
    'Pentagram', 'Mezarkabul', 'Murder King', 'Pitch Black Process', 'Sülfür Ensemble',
    'Black Tooth', 'Kramp', 'Objektif', 'Diken', 'Cenotaph', 'Suicide', 'Kök', 'Nekropsi',
    'Radical Noise', 'Rashit', 'Sabhankra', 'Hellsodomy', 'Kırmızı', 'Whisky', 'Hardstone',
    'Kaptan Kadavra', 'Bukağı', 'Metalium', 'Almora', 'Saints N Sinners', 'The Madcap',
    'Accept', 'Metallica', 'Iron Maiden', 'Megadeth', 'Black Sabbath', 'AC/DC',
    'Led Zeppelin', 'Pink Floyd', 'Queen', 'The Rolling Stones', 'Nirvana', 'Pearl Jam',
    'Alice in Chains', 'Soundgarden', "Guns N' Roses", 'Linkin Park', 'System of a Down',
    'Slipknot', 'Rammstein', 'Muse', 'Radiohead', 'Arctic Monkeys', 'The Strokes',
    'Red Hot Chili Peppers', 'Foo Fighters', 'Green Day', 'Blink-182', 'My Chemical Romance',
    'Korn', 'Limp Bizkit', 'Deftones', 'Avenged Sevenfold', 'Disturbed', 'Ghost', 'Gojira',
    'Arch Enemy', 'Amon Amarth', 'Nightwish', 'Epica', 'Deep Purple', 'Rainbow', 'Dio',
    'Judas Priest', 'Scorpions', 'Motörhead', 'W.A.S.P.', 'Slayer', 'Anthrax', 'Pantera',
    'Sepultura', 'Tool', 'Nine Inch Nails', 'The Smashing Pumpkins', 'Stone Temple Pilots',
    'Audioslave', 'Oasis', 'Blur', 'The Cure', 'The Smiths', 'Joy Division', 'Evanescence',
    'Within Temptation', 'Lacuna Coil', 'HIM', 'Type O Negative', 'Danzig', 'Mötley Crüe',
    'Def Leppard', 'Aerosmith', 'Bon Jovi', 'KISS', 'Whitesnake', 'Dream Theater', 'Opeth',
    'Porcupine Tree', 'Meshuggah', 'Trivium', 'Bullet For My Valentine', 'Midlake', 'Manowar',
    'Blind Guardian', 'Helloween', 'Kreator', 'Testament', 'Exodus', 'Overkill', 'Death',
    'Sex Pistols', 'Savatage', 'Katatonia', 'Death to All', 'Jinjer', 'Mastodon', 'Behemoth',
    'Satyricon', 'Mayhem', 'Emperor', 'Anathema', 'My Dying Bride', 'Tiamat', 'The Gathering',
    'The Pineapple Thief', 'Babymetal', 'Skunk Anansie', 'The Aristocrats', 'Gåte',
    'The Ringo Jets', 'Garbage', 'The Black Keys', 'Wolf Alice', 'Mac DeMarco', 'Suede', 'LP',
    'Dan Patlansky', 'Fabienne Erni', 'Altın Gün', 'Lalalar', 'She Past Away', 'Jakuzi', 'Brek',
    'Palmiyeler', 'Hedonutopia', 'Pilli Bebek', 'Yavuz Çetin', 'Emre Aydın', 'Ayna', 'Can Gox',
    'Dedubluman', 'Yedinci Ev', 'Nikbinler', 'Emre Fel', 'Bonnie Tyler', 'Gorillaz',
]

kara_liste_sanatcilari = [
    "Mahsun Kırmızıgül", "Zülfü Livaneli", "İbrahim Tatlıses",
    "Mabel Matiz", "Teoman", "Ceylan Ertem", "Suavi",
    "Yavuz Bingöl", "Can Bonomo", "Nazan Öncel",
    "Ajda Pekkan", "Fazıl Say", "Seda Sayan", "Aylin Aslım", "Şebnem Ferah",
    'Uzi', 'uzi', 'kayra', 'Motive', 'Çakal', 'Reckol', 'Lvbel C5', 'Batuflex', 'Murda', 'Sefo',
    'Gazapizm', 'Ezhel', 'Ben Fero', 'Khontkar', 'Ati242', 'Heijan', 'Muti',
    'Organize', 'Block3', 'Hidra', 'Şehinşah', 'Anıl Piyancı', 'Allame', 'Velet',
    'Joker', 'Sansar Salvo', 'Defkhan', 'Ege Çubukçu', 'Era7capone', 'Kobra Murat', 'Contra', 'Mary Jane',
    'Buray', 'Edis', 'Zeynep Bastık', 'Hadise', 'Gülşen', 'Hande Yener', 'Demet Akalın',
    'İrem Derici', 'Murat Boz', 'Serdar Ortaç', 'Berkay', 'Bilal Sonses', 'Semicenk',
    'Ebru Gündeş', 'Sibel Can', 'Hakan Altun', 'Mahsun Kırmızıgül', 'Özcan Deniz',
    'Funda Arar', 'Yıldız Tilbe', 'Mustafa Sandal', 'Bengü', 'Simge', 'İlyas Yalçıntaş', 'Cem Adrian', 'CemAdrian',
    'Gülden Karaböcek', 'Manifest', 'Feridun Düzağaç',
    'Taylor Swift', 'Justin Bieber', 'Drake', 'Kanye West', 'Bad Bunny',
    'Rihanna', 'Beyoncé', 'The Weeknd', 'Dua Lipa', 'Ariana Grande',
]


def sanatci_ismi_ayikla(konser_adi, ham_sanatci_adi="None"):
    aday_isim = ham_sanatci_adi if ham_sanatci_adi != "None" else konser_adi

    istenmeyen_ekler = [
        r'.*?\s+Sunar:', r'.*?\s+Presents:', r'\bSunar\b', r'\bPresents\b',
        r'\(.*?\)', r'\[.*?\]', r'\bKonseri\b', r'\bLive\b', r'\bAçık Hava\b',
        r'\bSenfonik\b', r'\bAcoustic\b', r'\bAkustik\b'
    ]

    temiz_isim = aday_isim
    for desen in istenmeyen_ekler:
        temiz_isim = re.sub(desen, '', temiz_isim, flags=re.IGNORECASE).strip()

    ayiricilar = [':', '-', '|']
    for ayirici in ayiricilar:
        if ayirici in temiz_isim:
            parcalar = temiz_isim.split(ayirici)
            for p in parcalar:
                p_temiz = p.strip()
                if p_temiz.lower() in [r.lower() for r in beyaz_liste_rock_sanatcilari]:
                    return p_temiz.title()

            temiz_isim = parcalar[-1].strip()
            break

    if temiz_isim.lower() == "ac/dc": return "AC/DC"

    return temiz_isim.title()


def sanatci_dogrula(sanatci_adi):
    if sanatci_adi.lower() == "canozan" or sanatci_adi.lower() == "can ozan":
        sanatci_adi = "Can Ozan"

    global onaylanmis_sanatcilar
    global reddedilen_sanatcilar_onbellek

    if sanatci_adi is None:
        return False, None

    temizlik_listesi = [
        r'\d+\.\s*yıl', r'\bft\.?.*', r'\bfeat\.?.*', r'\bpresents\b.*',
        r'\bsunar\b.*', r'\bwith\b.*', r'\&.*', r'\s+x\s+.*', r'\bkonseri\b'
    ]

    sanatci_adi_ham = sanatci_adi.split(":")[-1] if ":" in sanatci_adi else sanatci_adi
    sanatci_temiz = sanatci_adi_ham.lower()

    for r in temizlik_listesi:
        sanatci_temiz = re.sub(r, '', sanatci_temiz).strip()

    turkce_karakter_haritasi = str.maketrans("çğıöşüÇĞIÖŞÜ", "cgiosuCGIOSU")
    sanatci_final = sanatci_temiz.translate(turkce_karakter_haritasi).strip()

    for listedeki_isim in kara_liste_sanatcilari:
        if sanatci_final == listedeki_isim.lower().translate(turkce_karakter_haritasi).strip():
            print(f"Bilgi: Kara liste algılandı, '{listedeki_isim}' reddedildi.")
            return False, listedeki_isim

    for listedeki_isim in reddedilen_sanatcilar_onbellek:
        if sanatci_final == listedeki_isim.lower().translate(turkce_karakter_haritasi).strip():
            print(f"Bilgi: Önbellekten reddedildi: '{listedeki_isim}'.")
            return False, listedeki_isim

    for listedeki_isim in onaylanmis_sanatcilar:
        if sanatci_final == listedeki_isim.lower().translate(turkce_karakter_haritasi).strip():
            print(f"Bilgi: Önbellekten onaylandı: '{listedeki_isim}'.")
            return True, listedeki_isim

    for listedeki_isim in beyaz_liste_rock_sanatcilari:
        if sanatci_final == listedeki_isim.lower().translate(turkce_karakter_haritasi).strip():
            print(f"Bilgi: Beyaz liste onayı: '{listedeki_isim}' eklendi.")
            if listedeki_isim not in onaylanmis_sanatcilar:
                onaylanmis_sanatcilar.append(listedeki_isim)
            return True, listedeki_isim

    def kalici_hafizaya_yaz(isim, onay_durumu):
        try:
            supabase.table('groups_cache').insert({
                "group_name": isim,
                "true_if_approved": onay_durumu
            }).execute()
            print(f"Bilgi: Kalıcı hafızaya işlendi: {isim} -> {'Onaylandı' if onay_durumu else 'Reddedildi'}")
        except Exception as e:
            print(f"Kalıcı hafıza kayıt hatası: {e}")
            pass

        if onay_durumu:
            onaylanmis_sanatcilar.append(isim)
        else:
            reddedilen_sanatcilar_onbellek.append(isim)

    url = "http://ws.audioscrobbler.com/2.0/"
    params = {
        "method": "artist.getInfo",
        "artist": sanatci_final,
        "api_key": LASTFM_API_SECRET,
        "format": "json",
        "autocorrect": 1
    }

    try:
        time.sleep(random_waiting_generator())
        cevap = main_session.get(url, params=params, timeout=10)

        if cevap.status_code != 200:
            return False, None

        veri = cevap.json()
        if "artist" not in veri:
            print(f"Bilgi: Last.fm API sonucu bulunamadı: '{sanatci_final}'.")
            kalici_hafizaya_yaz(sanatci_temiz, False)
            return False, sanatci_final

        artist_data = veri["artist"]
        gercek_isim = artist_data.get("name", sanatci_final)

        tags = artist_data.get("tags", {}).get("tag", [])
        if isinstance(tags, dict): tags = [tags]

        etiket_listesi = [t.get("name", "").lower() for t in tags]
        kabul_edilenler = ['rock', 'metal', 'punk', 'grunge', 'alternative', 'indie rock']
        reddedilen_turler = [
            'hiphop', 'hip-hop', 'hip hop', 'trap', 'drill', 'rnb', 'latin',
            'k-pop', 'j-pop', 'house', 'trance', 'funk', 'soul', 'reggaeton',
        ]

        if any(any(k in etiket for k in reddedilen_turler) for etiket in etiket_listesi):
            print(f"Bilgi: Kategori uygun değil: '{gercek_isim}' reddedildi.")
            kalici_hafizaya_yaz(gercek_isim, False)
            return False, gercek_isim

        if any(any(k in etiket for k in kabul_edilenler) for etiket in etiket_listesi):
            print(f"Bilgi: Last.fm üzerinden onaylandı: '{gercek_isim}'.")
            kalici_hafizaya_yaz(gercek_isim, True)
            return True, gercek_isim

        print(f"Bilgi: Hedef tür bulunamadı: '{gercek_isim}' reddedildi.")
        kalici_hafizaya_yaz(gercek_isim, False)
        return False, gercek_isim

    except Exception as e:
        print(f"Sorgulama hatası: {e}")
        return False, None


# ----------------------------------------------------------------------------------------------------------------------------------------------------------

def mekan_sehir_eslestir(mekan):
    mekan_sehir_haritasi = {
        "Zorlu PSM - Turkcell Sahnesi": "İstanbul",
        "Zorlu PSM - Turkcell Sahnesi - İstanbul": "İstanbul",
        "Zorlu PSM - %100 Metal Studio": "İstanbul",
        "Zorlu PSM - Sky Lounge": "İstanbul",
        "Zorlu PSM - Vestel Amfi": "İstanbul",
        "KüçükÇiftlik Park": "İstanbul",
        "Maximum UNIQ Açıkhava": "İstanbul",
        "Maximum UNIQ Hall": "İstanbul",
        "Maximum UNIQ Box": "İstanbul",
        "Maximum UNIQ Lounge": "İstanbul",
        "Bonus Parkorman": "İstanbul",
        "Blind": "İstanbul",
        "Dorock XL Kadıköy": "İstanbul",
        "Dorock XL Beşiktaş": "İstanbul",
        "Dorock XL Venue": "İstanbul",
        "IF Performance Hall Beşiktaş": "İstanbul",
        "Ataköy Marina Arena": "İstanbul",
        "Salon İKSV": "İstanbul",
        "Beşiktaş Tüpraş Stadyumu": "İstanbul",
        "Volkswagen Arena": "İstanbul",
        "Harbiye Cemil Topuzlu Açıkhava Tiyatrosu": "İstanbul",
        "Turkcell Vadi": "İstanbul",
        "Kuruçeşme Açıkhava": "İstanbul",
        "Jolly Joker Vadi İstanbul": "İstanbul",
        "Jolly Joker Kartal İstMarina": "İstanbul",
        "Jolly Joker Kıyı İstanbul": "İstanbul",
        "Fişekhane Ana Sahne": "İstanbul",
        "Fişekhane Galeri": "İstanbul",
        "Mall of İstanbul MOİ Sahne": "İstanbul",
        "Dada Salon Kabarett": "İstanbul",
        "Tersane İstanbul": "İstanbul",
        "Life Park": "İstanbul",
        "BKM Mutfak Kadıköy": "İstanbul",
        "Cemal Reşit Rey Konser Salonu": "İstanbul",
        "Akatlar Kültür Merkezi": "İstanbul",
        "Kadıköy Sahne": "İstanbul",
        "The Wall Kadıköy": "İstanbul",
        "Babylon": "İstanbul",
        "Salon İKSV - İstanbul": "İstanbul",
        "Life Park - İstanbul": "İstanbul",
        "Swissotel The Bosphorus - İstanbul": "İstanbul",
        "Moda Kayıkhane": "İstanbul",
        "Zorlu PSM - %100 Studio - İstanbul": "İstanbul",

        "Jolly Joker Ankara": "Ankara",
        "IF Performance Hall Ankara": "Ankara",
        "Milyon Performance Hall Ankara": "Ankara",
        "CSO Ada Ankara": "Ankara",
        "CSO Ada Ankara Ana Salon": "Ankara",
        "CSO Ada Ankara Mavi Salon": "Ankara",
        "CerModern": "Ankara",
        "ODTÜ Vişnelik": "Ankara",
        "Congresium Ankara": "Ankara",
        "Ankara Spor Salonu": "Ankara",
        "6:45 KK Ankara": "Ankara",
        "Meb Şura Salonu": "Ankara",
        "Ankara Sanat Tiyatrosu": "Ankara",
        "Nazım Hikmet Kültür Merkezi": "Ankara",
        "Yenimahalle Bld. Dört Mevsim Tiyatro Salonu": "Ankara",
        "Milyon Performance Hall": "Ankara",
        "IF Performance Hall Tunus": "Ankara",
        "CerModern Açık Hava - Ankara": "Ankara",
        "Ankara Oran Açık Hava Sahnesi": "Ankara",

        "SoldOut Performance Hall": "İzmir",
        "İzmir Arena": "İzmir",
        "Ooze Venue": "İzmir",
        "Kültürpark Açıkhava Tiyatrosu": "İzmir",
        "Bostanlı Suat Taşer Tiyatrosu": "İzmir",
        "Hangout PSM": "İzmir",
        "Hangout Cure": "İzmir",
        "İzmir Tarihi Havagazı Fabrikası": "İzmir",
        "Bornova Aşık Veysel Açıkhava Tiyatrosu": "İzmir",
        "Ahmed Adnan Saygun Sanat Merkezi": "İzmir",
        "Urla Dam": "İzmir",
        "Alsancak Tarihi Havagazı Fabrikası": "İzmir",
        "İzmir Kültürpark Açık Hava Tiyatrosu": "İzmir",
        "Bornova Aşık Veysel Açık Hava Tiyatrosu": "İzmir",

        "Bursa Suare": "Bursa",
        "Jolly Joker Bursa": "Bursa",
        "Podyum Park": "Bursa",
        "Milyon Performance Hall Eskişehir": "Eskişehir",
        "IF Performance Hall Eskişehir": "Eskişehir",
        "SPR Pub": "Eskişehir",
        "Jolly Joker Antalya": "Antalya",
        "Holly Stone Performance Hall Antalya": "Antalya",
        "Antalya Açıkhava Tiyatrosu": "Antalya",
        "01 Burda PGM": "Adana",
        "Jolly Joker Adana": "Adana",
        "Hayal Kahvesi Kocaeli": "Kocaeli",
        "Jolly Joker Kocaeli": "Kocaeli",
        "Jolly Joker Gaziantep": "Gaziantep",
        "Holly Stone Performance Hall Denizli": "Denizli",
        "Jolly Joker Mersin": "Mersin",
        "Jolly Joker Kayseri": "Kayseri",
        "Gaziantep Mavera KSM Ana Salon": "Gaziantep",
        "Samsun Büyükşehir Belediyesi Sanat Merkezi": "Samsun",
        "Konya Selçuklu Kongre Merkezi": "Konya",
        "Vecihi Hürkuş Havacılık ve Teknoloji Parkı - Eskişehir": "Eskişehir",
        "Eskişehir Kent Park Yeni Festival Alanı": "Eskişehir",
        "Eskişehir Fuar ve Kongre Merkezi": "Eskişehir",
        "Denizli Açık Hava Tiyatrosu": "Denizli",
        "Holly Stone Performance Hall Diyarbakır": "Diyarbakır",
        "Diyarbakır Sezai Karakoç Kültür Merkezi": "Diyarbakır",
        "Antalya Açıkhava": "Antalya",
        "Çukurova Üniversitesi Açık Hava Tiyatrosu - Adana": "Adana",
        "Orpheus Açık Hava Amfi Sahnesi": "Şanlıurfa",
        "Samsun Doğu Park Amfi Tiyatro": "Samsun",
        "Çotanak Spor Kompleksi": "Giresun",
        "Ayvalık Amfi Tiyatro - Balıkesir": "Balıkesir",
        "Merinos AKKM Osmangazi Salonu - Bursa": "Bursa",
        "Selçuklu Kongre Merkezi - Konya": "Konya",
        "EKM Erciyes Kültür Merkezi - Kayseri": "Kayseri",
        "Mersin Yenişehir Belediyesi Atatürk Kültür Merkezi": "Mersin"
    }

    sehir = mekan_sehir_haritasi.get(mekan, "Şehir bilgisi bulunamadı.")
    return sehir


# ----------------------------------------------------------------------------------------------------------------------------------------------------------

def il_kodu_getir(isim):
    sehirler_sozlugu = {
        "adana": 1, "adiyaman": 2, "afyonkarahisar": 3, "agri": 4, "amasya": 5,
        "ankara": 6, "antalya": 7, "artvin": 8, "aydin": 9, "balikesir": 10,
        "bilecik": 11, "bingol": 12, "bitlis": 13, "bolu": 14, "burdur": 15,
        "bursa": 16, "canakkale": 17, "cankiri": 18, "corum": 19, "denizli": 20,
        "diyarbakir": 21, "edirne": 22, "elazig": 23, "erzincan": 24, "erzurum": 25,
        "eskisehir": 26, "gaziantep": 27, "giresun": 28, "gumushane": 29, "hakkari": 30,
        "hatay": 31, "isparta": 32, "mersin": 33, "istanbul": 34, "izmir": 35,
        "kars": 36, "kastamonu": 37, "kayseri": 38, "kirklareli": 39, "kirsehir": 40,
        "kocaeli": 41, "konya": 42, "kutahya": 43, "malatya": 44, "manisa": 45,
        "kahramanmaras": 46, "mardin": 47, "mugla": 48, "mus": 49, "nevsehir": 50,
        "nigde": 51, "ordu": 52, "rize": 53, "sakarya": 54, "samsun": 55,
        "siirt": 56, "sinop": 57, "sivas": 58, "tekirdag": 59, "tokat": 60,
        "trabzon": 61, "tunceli": 62, "sanliurfa": 63, "usak": 64, "van": 65,
        "yozgat": 66, "zonguldak": 67, "aksaray": 68, "bayburt": 69, "karaman": 70,
        "kirikkale": 71, "batman": 72, "sirnak": 73, "bartin": 74, "ardahan": 75,
        "igdir": 76, "yalova": 77, "karabuk": 78, "kilis": 79, "osmaniye": 80,
        "duzce": 81, "istanbul avrupa": 34, "istanbul asya": 34, "istanbul anadolu": 34, "istanbulanadolu": 34,

        # Istanbul ilce eslestirmeleri
        "ataşehir": 34, "kartal": 34, "kadıköy": 34, "beşiktaş": 34, "şişli": 34,
        "beyoğlu": 34, "sarıyer": 34, "bakırköy": 34, "beylikdüzü": 34, "maltepe": 34,
        "pendik": 34, "üsküdar": 34, "zeytinburnu": 34, "fatih": 34, "eyüpsultan": 34,
        "başakşehir": 34, "gaziosmanpaşa": 34
    }

    sehirler_sozlugu_turkce = {
        "adana": 1, "adıyaman": 2, "afyonkarahisar": 3, "ağrı": 4, "amasya": 5,
        "ankara": 6, "antalya": 7, "artvin": 8, "aydın": 9, "balıkesir": 10,
        "bilecik": 11, "bingöl": 12, "bitlis": 13, "bolu": 14, "burdur": 15,
        "bursa": 16, "çanakkale": 17, "çankırı": 18, "çorum": 19, "denizli": 20,
        "diyarbakır": 21, "edirne": 22, "elazığ": 23, "erzincan": 24, "erzurum": 25,
        "eskişehir": 26, "gaziantep": 27, "giresun": 28, "gümüşhane": 29, "hakkari": 30,
        "hatay": 31, "ısparta": 32, "mersin": 33, "istanbul": 34, "izmir": 35,
        "kars": 36, "kastamonu": 37, "kayseri": 38, "kırklareli": 39, "kırşehir": 40,
        "kocaeli": 41, "konya": 42, "kütahya": 43, "malatya": 44, "manisa": 45,
        "kahramanmaraş": 46, "mardin": 47, "muğla": 48, "muş": 49, "nevşehir": 50,
        "niğde": 51, "ordu": 52, "rize": 53, "sakarya": 54, "samsun": 55,
        "siirt": 56, "sinop": 57, "sivas": 58, "tekirdağ": 59, "tokat": 60,
        "trabzon": 61, "tunceli": 62, "şanlıurfa": 63, "uşak": 64, "van": 65,
        "yozgat": 66, "zonguldak": 67, "aksaray": 68, "bayburt": 69, "karaman": 70,
        "kırıkkale": 71, "batman": 72, "şırnak": 73, "bartın": 74, "ardahan": 75,
        "ığdır": 76, "yalova": 77, "karabük": 78, "kilis": 79, "osmaniye": 80,
        "düzce": 81, "istanbul avrupa": 34, "istanbul asya": 34, "istanbul anadolu": 34, "istanbulanadolu": 34,

        "ataşehir": 34, "kartal": 34, "kadıköy": 34, "beşiktaş": 34, "şişli": 34,
        "beyoğlu": 34, "sarıyer": 34, "bakırköy": 34, "beylikdüzü": 34, "maltepe": 34,
        "pendik": 34, "üsküdar": 34, "zeytinburnu": 34, "fatih": 34, "eyüpsultan": 34,
        "başakşehir": 34, "gaziosmanpaşa": 34
    }

    if isim == "İstanbul": return 34
    if isim == "İstanbul Anadolu": return 34
    if isim == "İstanbul Avrupa": return 34
    if isim == "İzmir": return 35

    isim = isim.lower().strip()
    dondurulecek = sehirler_sozlugu.get(isim, None)
    if dondurulecek is None:
        dondurulecek = sehirler_sozlugu_turkce.get(isim, None)

    # Eslesme bulunamazsa ve icinde "istanbul" varsa, varsayilan atama.
    if dondurulecek is None and "istanbul" in isim:
        return 34

    return dondurulecek


def il_adi_getir(plaka):
    sehirler_sozlugu = {
        "Adana": 1, "Adıyaman": 2, "Afyonkarahisar": 3, "Ağrı": 4, "Amasya": 5,
        "Ankara": 6, "Antalya": 7, "Artvin": 8, "Aydın": 9, "Balıkesir": 10,
        "Bilecik": 11, "Bingöl": 12, "Bitlis": 13, "Bolu": 14, "Burdur": 15,
        "Bursa": 16, "Çanakkale": 17, "Çankırı": 18, "Çorum": 19, "Denizli": 20,
        "Diyarbakır": 21, "Edirne": 22, "Elazığ": 23, "Erzincan": 24, "Erzurum": 25,
        "Eskişehir": 26, "Gaziantep": 27, "Giresun": 28, "Gümüşhane": 29, "Hakkari": 30,
        "Hatay": 31, "Isparta": 32, "Mersin": 33, "İstanbul": 34, "İzmir": 35,
        "Kars": 36, "Kastamonu": 37, "Kayseri": 38, "Kırklareli": 39, "Kırşehir": 40,
        "Kocaeli": 41, "Konya": 42, "Kütahya": 43, "Malatya": 44, "Manisa": 45,
        "Kahramanmaraş": 46, "Mardin": 47, "Muğla": 48, "Muş": 49, "Nevşehir": 50,
        "Niğde": 51, "Ordu": 52, "Rize": 53, "Sakarya": 54, "Samsun": 55,
        "Siirt": 56, "Sinop": 57, "Sivas": 58, "Tekirdağ": 59, "Tokat": 60,
        "Trabzon": 61, "Tunceli": 62, "Şanlıurfa": 63, "Uşak": 64, "Van": 65,
        "Yozgat": 66, "Zonguldak": 67, "Aksaray": 68, "Bayburt": 69, "Karaman": 70,
        "Kırıkkale": 71, "Batman": 72, "Şırnak": 73, "Bartın": 74, "Ardahan": 75,
        "Iğdır": 76, "Yalova": 77, "Karabük": 78, "Kilis": 79, "Osmaniye": 80,
        "Düzce": 81
    }
    plakalar_sozlugu = {v: k for k, v in sehirler_sozlugu.items()}
    sonuc = plakalar_sozlugu.get(plaka, None)
    return sonuc.capitalize() if sonuc else None


# ----------------------------------------------------------------------------------------------------------------------------------------------------------

def bubilet_verilerini_getir():
    hedef_iller = [34, 1, 6, 7, 9, 10, 11, 16, 17, 19, 20, 21, 22, 23, 25, 26, 27, 29, 32, 33,
                   35, 38, 39, 41, 42, 43, 44, 45, 48, 54, 55, 59, 61, 62, 65, 67, 69, 71, 72, 77, 81]

    for sehir_kodu in hedef_iller:
        bubilet_api_url = f"https://platform.api.bubilet.com.tr/event/city/{sehir_kodu}/tag/2"
        print(f"Konserlerin alındığı şehir: {il_adi_getir(sehir_kodu)}")
        time.sleep(random_waiting_generator())

        cevap = main_session.get(bubilet_api_url, headers=headers)

        if cevap.status_code != 200 or "application/json" not in cevap.headers.get("Content-Type", ""):
            print(f"Uyarı: API bağlantısı sağlanamadı. Durum Kodu: {cevap.status_code}. Şehir atlanıyor.")
            continue

        bu_sehrin_konserleri = cevap.json()

        print(f"{il_adi_getir(sehir_kodu)} şehrinde {len(bu_sehrin_konserleri)} adet konser bulundu. Listeleniyor:")
        print("-" * 75)

        for konser in bu_sehrin_konserleri:
            konser_adi = konser['name']
            sanatcilar_listesi = konser['performers']
            konser_tarihi_ilk = konser['dates'][0] if len(konser['dates']) > 0 else "Tarih belirsiz"

            konser_tarihi = ""
            konser_saati = ""
            yatay_resim_URL_ham = konser['files']
            yatay_resim_URL = "Resim bilgisi bulunamadı"

            for foto in yatay_resim_URL_ham:
                if foto['displayArea'] == "yatayResim":
                    yatay_resim_URL = "https://cdn.bubilet.com.tr" + foto['url']
                    break
                else:
                    yatay_resim_URL = "https://cdn.bubilet.com.tr" + yatay_resim_URL_ham[0]['url']

            rock_mi = False
            sehir_dogru_mu = konser['venues'][0]['cityId'] == sehir_kodu

            if sehir_dogru_mu and len(sanatcilar_listesi) > 0:
                sanatci_num = 0
                for var in sanatcilar_listesi:
                    sanatci = konser['performers'][sanatci_num]['name'] if len(konser['performers']) > 0 else "None"
                    sanatci_slug = konser['performers'][sanatci_num]['slug'] if len(
                        konser['performers']) > 0 else "None"

                    turkce_karakter_haritasi = str.maketrans("çğıöşüÇĞIÖŞÜ", "cgiosuCGIOSU")
                    konser_sehri = il_adi_getir(sehir_kodu).replace('İ', 'i').replace('ı', 'i').lower().translate(
                        turkce_karakter_haritasi).strip()
                    konser_slug = konser['slug']
                    konser_sayfasi = f"https://www.bubilet.com.tr/{konser_sehri}/etkinlik/{konser_slug}"

                    rock_mi, sanatci_adi = sanatci_dogrula(
                        konser['performers'][sanatci_num]['slug'].replace("-", " ")) if len(
                        konser['performers']) > 0 else "None"

                    if sanatci_adi == "sanatci":
                        sanatci_adi = "BİLGİ YOK"

                    baslangic_fiyati = konser['discountedPrice'] if konser['discountedPrice'] else 0

                    if rock_mi:
                        if konser_tarihi_ilk != "Tarih belirsiz":
                            konser_gunu = konser_tarihi_ilk[8:10]
                            konser_ayi = konser_tarihi_ilk[5:7]
                            konser_yili = konser_tarihi_ilk[0:4]
                            konser_saati_saat = str((int(konser_tarihi_ilk[11:13]) + 3) % 24)
                            konser_saati_dakika = konser_tarihi_ilk[14:16]
                            konser_saati = konser_saati_saat + ":" + konser_saati_dakika
                            konser_tarihi = konser_gunu + "/" + konser_ayi + "/" + konser_yili

                        konser_mekani = konser['venues'][0]['name'] if len(
                            konser['venues']) else "Mekan bilgisi bulunamadı"

                        print(f"Plaka: {sehir_kodu}\n"
                              f"Tarih: {konser_tarihi}\n"
                              f"Saat: {konser_saati}\n"
                              f"Konser Adı: {konser_adi}\n"
                              f"Sanatçı: {sanatci_adi}\n"
                              f"Mekan: {konser_mekani}\n"
                              f"Yatay Resim: {yatay_resim_URL}\n"
                              f"Veri kaynağı: bubilet\n"
                              f"Konser URL'si: {konser_sayfasi}\n"
                              f"Başlangıç Fiyatı: {baslangic_fiyati}\n"
                              f"{'-' * 75}")

                        konser_kaydet(
                            plaka=sehir_kodu,
                            tarih=konser_tarihi,
                            saat=konser_saati,
                            konser_adi=konser_adi,
                            sanatci=sanatci_adi,
                            mekan=konser_mekani if konser_mekani else "mekan bilgisi alınamadı",
                            yatay_resim=yatay_resim_URL,
                            veri_kaynagi="bubilet",
                            konser_url=konser_sayfasi,
                            fiyat=baslangic_fiyati
                        )

                    sanatci_num += 1

    return


# ----------------------------------------------------------------------------------------------------------------------------------------------------------

def lastfm_foto_getir(sanatci_adi):
    global foto_onbellek
    varsayilan_foto = "Resim URL bilgisi alınamadı"

    if not sanatci_adi: return varsayilan_foto

    url = "http://ws.audioscrobbler.com/2.0/"
    parametreler = {
        "method": "artist.getinfo",
        "artist": sanatci_adi,
        "api_key": LASTFM_API_SECRET,
        "format": "json"
    }

    try:
        cevap = main_session.get(url, params=parametreler, timeout=5)
        veri = cevap.json()

        if "artist" in veri and "image" in veri["artist"]:
            resimler = veri["artist"]["image"]
            for resim in reversed(resimler):
                if resim["#text"]:
                    foto_onbellek[sanatci_adi] = resim["#text"]
                    return resim["#text"]

    except Exception as e:
        print(f"Last.fm API bağlantı hatası: {e}")

    return varsayilan_foto


def itunes_foto_getir(sanatci_adi):
    global foto_onbellek
    varsayilan_foto = "Resim URL bilgisi alınamadı"

    if not sanatci_adi: return varsayilan_foto
    if foto_onbellek.get(sanatci_adi) is not None: return foto_onbellek.get(sanatci_adi)

    url = "https://itunes.apple.com/search"
    parametreler = {
        "term": sanatci_adi, "media": "music",
        "entity": "song", "limit": 1
    }

    try:
        cevap = main_session.get(url, params=parametreler, timeout=5)
        veri = cevap.json()

        if veri.get("resultCount", 0) > 0:
            kucuk_foto_url = veri["results"][0].get("artworkUrl100", "")
            if kucuk_foto_url:
                buyuk_foto_url = kucuk_foto_url.replace("100x100bb", "600x600bb")
                foto_onbellek[sanatci_adi] = buyuk_foto_url
                return buyuk_foto_url

    except Exception as e:
        print(f"iTunes API bağlantı hatası: {e}")

    return varsayilan_foto


def deezer_foto_getir(sanatci_adi):
    global foto_onbellek

    if foto_onbellek.get(sanatci_adi) is not None: return foto_onbellek.get(sanatci_adi)

    if not sanatci_adi: return itunes_foto_getir(sanatci_adi)

    url = "https://api.deezer.com/search/artist"
    parametreler = {"q": sanatci_adi}

    try:
        cevap = main_session.get(url, params=parametreler, timeout=5)
        veri = cevap.json()

        if "data" in veri and len(veri["data"]) > 0:
            aranan_sanatci = sanatci_adi.lower().strip()

            for sonuc in veri["data"]:
                gelen_sanatci = sonuc.get("name", "").lower().strip()

                if aranan_sanatci == gelen_sanatci or aranan_sanatci in gelen_sanatci:
                    deezer_foto = sonuc.get("picture_xl") or sonuc.get("picture_big")
                    yasakli_desenler = ["/images/artist//", "default", "06277afa642708c2ee03eac72bda7ad2"]

                    if deezer_foto and not any(yasak in deezer_foto for yasak in yasakli_desenler):
                        foto_onbellek[sanatci_adi] = deezer_foto
                        return deezer_foto
                    else:
                        print(f"Uyarı: Deezer'da '{sanatci_adi}' için varsayılan fotoğraf bulundu, iTunes'a geçiliyor.")
                        return itunes_foto_getir(sanatci_adi)

            return itunes_foto_getir(sanatci_adi)

    except Exception as e:
        print(f"Deezer API hatası: {e}")

    return itunes_foto_getir(sanatci_adi)


# ----------------------------------------------------------------------------------------------------------------------------------------------------------

def passo_verilerini_getir():
    sonuclar = []
    kategoriler = {"Heavy Metal": "38617", "Pop-Rock": "13617"}

    print("--- PASSO TARAMASI BAŞLATILDI ---")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        print("Bilgi: Playwright başlatılıyor...")
        page.goto("https://www.passo.com.tr/", wait_until="networkidle")
        time.sleep(random_waiting_generator())
        try:
            page.locator("text='Kapat'").click(timeout=2000)
        except:
            pass

        for kategori_adi, genre_id in kategoriler.items():
            print(f"\n---> {kategori_adi} kategorisi (ID: {genre_id}) Taranıyor...")
            baslangic = 0
            while True:
                payload = {"SubGenreId": genre_id, "LanguageId": 118, "from": baslangic, "size": 53}
                veri = page.evaluate("""async (params) => {
                    const resp = await fetch("https://ticketingweb.passo.com.tr/api/passoweb/allevents", {
                        method: "POST", 
                        headers: {
                            "Content-Type": "application/json",
                            "Accept": "application/json, text/plain, */*",
                            "Origin": "https://www.passo.com.tr"
                        },
                        credentials: "omit",
                        body: JSON.stringify(params.p)
                    });
                    return await resp.json();
                }""", {"p": payload})

                value_list = veri.get("valueList", [])
                if not value_list: break

                for konser in value_list:
                    seo_title = konser.get("seoTitle", "")
                    konser_adi = seo_title.split("|")[0].strip() if "|" in seo_title else konser.get("name",
                                                                                                     "Bilinmeyen")

                    ham_sanatci = sanatci_ismi_ayikla(konser_adi)
                    rock_mi, ham_sanatci = sanatci_dogrula(ham_sanatci)

                    if kategori_adi == "Pop-Rock":
                        if not rock_mi: continue

                    konser_url = f"https://www.passo.com.tr/tr/etkinlik/{konser.get('seoUrl')}/{konser.get('id')}"
                    print(f"\nİşleniyor: {konser_adi}. Detaylar alınıyor...")

                    detay_sayfasi = context.new_page()
                    fiyat = "Bilgi yok."
                    gorsel_url = "Yok"

                    try:
                        detay_sayfasi.goto(konser_url, wait_until="domcontentloaded", timeout=15000)

                        gorsel_loc = detay_sayfasi.locator("img.detail-img").first
                        gorsel_loc.wait_for(state="attached", timeout=8000)
                        raw_src = gorsel_loc.get_attribute("src")

                        if raw_src:
                            if raw_src.startswith("//"):
                                gorsel_url = f"https:{raw_src}"
                            elif raw_src.startswith("/"):
                                gorsel_url = f"https://www.passo.com.tr{raw_src}"
                            else:
                                gorsel_url = raw_src

                        satis_basligi = detay_sayfasi.locator("h4:has-text('Satış')").first
                        satis_basligi.wait_for(state="attached", timeout=8000)
                        satirlar = detay_sayfasi.locator("h4:has-text('Satış') ~ ul li").all_text_contents()

                        if satirlar:
                            fiyat = [s.split(":")[-1].strip() for s in satirlar if ":" in s][-1]
                            fiyat_once = fiyat.split(",")[0].strip()
                            fiyat_sonra = fiyat.split(",")[1].strip()
                            fiyat = fiyat_once + '.' + fiyat_sonra
                            fiyat = fiyat.replace('₺', '')
                    except:
                        pass
                    finally:
                        detay_sayfasi.close()

                    mekan = konser.get("venueName")
                    tarih = konser.get("date")

                    yil = tarih[0:4]
                    ay = tarih[5:7]
                    gun = tarih[8:10]
                    saat = tarih[11:16]
                    tarih_formatli = gun + "/" + ay + "/" + yil

                    sehir = mekan_sehir_eslestir(mekan)
                    plaka = il_kodu_getir(sehir)

                    sonuclar.append({
                        "kategori": kategori_adi, "sanatci": ham_sanatci,
                        "mekan": mekan, "tarih": tarih_formatli,
                        "url": konser_url, "gorsel": gorsel_url, "fiyat": fiyat, "sehir": sehir, "plaka": plaka
                    })

                    print(f"Plaka: {plaka}\n"
                          f"Tarih: {tarih_formatli}\n"
                          f"Saat: {saat}\n"
                          f"Konser Adı: {konser_adi}\n"
                          f"Sanatçı: {ham_sanatci}\n"
                          f"Mekan: {mekan}\n"
                          f"Yatay Resim: {gorsel_url}\n"
                          f"Veri kaynağı: passo\n"
                          f"Konser URL'si: {konser_url}\n"
                          f"Başlangıç Fiyatı: {fiyat}\n")

                    konser_kaydet(
                        plaka=plaka,
                        tarih=tarih_formatli,
                        saat=saat,
                        konser_adi=konser_adi,
                        sanatci=ham_sanatci,
                        mekan=mekan,
                        yatay_resim=gorsel_url,
                        veri_kaynagi="passo",
                        konser_url=konser_url,
                        fiyat=fiyat
                    )

                    time.sleep(random_waiting_generator())

                baslangic += 53
                time.sleep(random_waiting_generator())
        browser.close()
    return sonuclar


# ----------------------------------------------------------------------------------------------------------------------------------------------------------

def biletix_hizli_filtre(sanatci_adi):
    if sanatci_adi is None:
        return False, None

    metin_temizlik_listesi = [
        r'\d+\.\s*yıl', r'\bft\.?.*', r'\bfeat\.?.*', r'\bpresents\b.*',
        r'\bsunar\b.*', r'\bwith\b.*', r'\&.*', r'\s+x\s+.*', r'\bkonseri\b'
    ]

    sanatci_ham = sanatci_adi.split(":")[-1] if ":" in sanatci_adi else sanatci_adi
    sanatci_temiz = sanatci_ham.lower()

    for r in metin_temizlik_listesi:
        sanatci_temiz = re.sub(r, '', sanatci_temiz).strip()

    turkce_karakter_haritasi = str.maketrans("çğıöşüÇĞIÖŞÜ", "cgiosuCGIOSU")
    sanatci_final = sanatci_temiz.translate(turkce_karakter_haritasi).strip()

    for listedeki_isim in kara_liste_sanatcilari:
        if sanatci_final == listedeki_isim.lower().translate(turkce_karakter_haritasi).strip():
            print(f"Bilgi: Kara liste algılandı. '{listedeki_isim}' reddedildi.")
            return False, listedeki_isim

    return True, sanatci_adi


def biletix_konser_isleyici(konser):
    konser_adi = konser.get('name', 'Konser Adı Yok')
    embedded_data = konser.get('_embedded', {})
    attractions_listesi = embedded_data.get('attractions', [])
    sanatci = attractions_listesi[0].get('name', "None") if attractions_listesi else "None"

    rock_mi, temiz_sanatci = sanatci_dogrula(sanatci)

    if not rock_mi:
        return None

    tarih_ham = konser.get('dates', {}).get('start', {}).get('localDate', '2026-01-01')
    tarih_gun = tarih_ham[8:10]
    tarih_ay = tarih_ham[5:7]
    tarih_yil = tarih_ham[0:4]

    # İleri tarihli test verilerini filtreleme
    if int(tarih_yil) > 2027:
        return None

    tarih = f"{tarih_gun}/{tarih_ay}/{tarih_yil}"
    saat_ilk = konser.get('dates', {}).get('start', {}).get('localTime', "00:00")
    saat = saat_ilk[0:5]

    venues = konser.get('_embedded', {}).get('venues', [{}])
    mekan = venues[0].get('name', 'Mekan Bilinmiyor') if venues else 'Mekan Bilinmiyor'
    sehir_adi = venues[0].get('city', {}).get('name', 'Şehir Yok') if venues else 'Şehir Yok'
    sehir_plakasi = il_kodu_getir(sehir_adi)

    yatay_resim_url = ""
    resimler = konser.get('images', [])
    for resim in resimler:
        if resim.get('ratio') == "16_9":
            yatay_resim_url = resim.get('url', '')
            break

    if not yatay_resim_url:
        yatay_resim_url = deezer_foto_getir(sanatci)

    fiyat_bilgisi = "Fiyat Okunamadı"
    fiyat_ranges = konser.get('priceRanges', [])
    if fiyat_ranges:
        min_fiyat = fiyat_ranges[0].get('min', '0')
        para_birimi = fiyat_ranges[0].get('currency', 'TRY')
        fiyat_bilgisi = f"{min_fiyat} {para_birimi}"

    etkinlik_sayfasi = konser.get('url', 'URL Yok')

    cikti = (
        f"---------------------------------------------------------------\n"
        f"Plaka: {sehir_plakasi}\n"
        f"Tarih: {tarih}\n"
        f"Saat: {saat}\n"
        f"Konser Adı: {konser_adi}\n"
        f"Sanatçı: {sanatci}\n"
        f"Mekan: {mekan}\n"
        f"Yatay Resim: {yatay_resim_url}\n"
        f"Veri kaynağı: biletix\n"
        f"Konser URL'si: {etkinlik_sayfasi}\n"
        f"Başlangıç Fiyatı: {fiyat_bilgisi}\n"
    )

    konser_kaydet(
        plaka=sehir_plakasi,
        tarih=tarih,
        saat=saat,
        konser_adi=konser_adi,
        sanatci=sanatci,
        mekan=mekan,
        yatay_resim=yatay_resim_url,
        veri_kaynagi="biletix",
        konser_url=etkinlik_sayfasi,
        fiyat=fiyat_bilgisi
    )

    return cikti


def biletix_verilerini_getir():
    print("\n--- BİLETİX TARAMASI BAŞLATILDI ---")

    aranan_muzik_turleri = [
        'Rock', 'Metal', 'Heavy Metal', 'Progressive Rock',
        'Alternative Rock', 'Indie Rock', 'Punk', 'Hard Rock'
    ]

    benzersiz_konserler = {}

    for tur in aranan_muzik_turleri:
        print(f"Bilgi: '{tur}' kategorisi taranıyor...")
        ilk_url = f"https://app.ticketmaster.com/discovery/v2/events.json?countryCode=TR&classificationName={tur}&size=200&page=0&apikey={TICKETMASTER_API_SECRET}"

        try:
            time.sleep(random_waiting_generator())
            ilk_cevap = main_session.get(ilk_url).json()
            sayfa_sayisi = ilk_cevap.get('page', {}).get('totalPages', 0)

            for dongu in range(sayfa_sayisi):
                guncel_url = f"https://app.ticketmaster.com/discovery/v2/events.json?countryCode=TR&classificationName={tur}&size=200&page={dongu}&apikey={TICKETMASTER_API_SECRET}"
                time.sleep(random_waiting_generator())
                cevap = main_session.get(guncel_url).json()

                if '_embedded' in cevap and 'events' in cevap['_embedded']:
                    for konser in cevap['_embedded']['events']:
                        konser_id = konser.get('id')
                        if konser_id:
                            benzersiz_konserler[konser_id] = konser
                else:
                    pass

        except Exception as e:
            print(f"Hata: '{tur}' kategorisi işlenirken hata oluştu: {e}")

    tum_konserler_listesi = list(benzersiz_konserler.values())
    print(f"Bilgi: Toplam {len(tum_konserler_listesi)} farklı konser bulundu. İşlem başlatılıyor...")

    konser_sayisi = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        sonuclar = executor.map(biletix_konser_isleyici, tum_konserler_listesi)
        for cikti in sonuclar:
            if cikti:
                print(cikti)
                konser_sayisi += 1

    print("-" * 50)
    print(f"Biletix taraması tamamlandı. Eklenen tekil konser sayısı: {konser_sayisi}")


# ==============================================================================
# --- 2. BİLETİNİAL: VERİ TOPLAMA VE İŞLEME ---
# ==============================================================================

def biletinial_detay_getir(seo_url, hedef_sehir):
    """Konser detay sayfasından veri çeker."""
    detay_url = f"https://biletinial.com/tr-tr/muzik/{seo_url}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": "https://biletinial.com/tr-tr/muzik"
    }

    yatay_resim = "Resim bulunamadı"
    fiyat = "Fiyat Okunamadı"
    sanatci_adi = "Sanatçı Okunamadı"
    konser_adi = "Konser Adı Okunamadı"

    try:
        cevap = main_session.get(detay_url, headers=headers, timeout=10)
        soup = BeautifulSoup(cevap.text, 'html.parser')

        h1_tag = soup.find("h1")
        if h1_tag:
            konser_adi = h1_tag.get_text(strip=True)

        performer_meta = soup.find("meta", {"itemprop": "performer"})
        if performer_meta and performer_meta.get("content"):
            sanatci_adi = performer_meta["content"].strip()
        else:
            person_div = soup.find("div", class_="yds_person_details")
            if person_div and person_div.find("p"):
                sanatci_adi = person_div.find("p").get_text(strip=True)

        if sanatci_adi == "Sanatçı Okunamadı" or sanatci_adi is None:
            _, sanatci_adi = sanatci_dogrula(konser_adi)

        banner_div = soup.find("div", class_="yds_cinema_details_info")
        if banner_div and 'style' in banner_div.attrs:
            style_str = banner_div['style']
            match = re.search(r'url\((.*?)\)', style_str)
            if match:
                yatay_resim = match.group(1).strip("'\"")
                if yatay_resim.startswith("/"):
                    yatay_resim = "https://biletinial.com" + yatay_resim
                elif not yatay_resim.startswith("http"):
                    yatay_resim = "https://biletinial.com/" + yatay_resim

        if yatay_resim == "Resim bulunamadı":
            og_image = soup.find("meta", property="og:image")
            if og_image:
                yatay_resim = og_image["content"]

        sehir_blogu = soup.find("div", {"data-sehir": hedef_sehir.strip()})
        if sehir_blogu:
            price_tag = sehir_blogu.find("span", class_="price-info")
            if price_tag:
                fiyat_ham = price_tag.get_text(strip=True)
                if "₺" in fiyat_ham:
                    temiz_fiyat = fiyat_ham.split("₺")[0].strip()
                    fiyat = temiz_fiyat.replace('.', '').replace(',', '.')
                else:
                    fiyat = fiyat_ham.replace('.', '').replace(',', '.')

        return yatay_resim, fiyat, sanatci_adi, konser_adi

    except Exception as e:
        return "Resim hatası", "Fiyat hatası", "Sanatçı hatası", "Konser hatası"


def biletinial_konser_isleyici(konser):
    seo_url = konser.get("seoUrl")
    sehir_ham = konser.get("cityName", "Belirsiz")
    mekan_ismi = konser.get("saloonName", "Mekan Bilinmiyor")
    plaka = il_kodu_getir(sehir_ham)
    konser_adi_api = konser.get("name", "Konser Adı Okunamadı")

    seanslar = konser.get("seances", [])
    ilk_seans = seanslar[0] if seanslar else "2026-01-01T00:00:00"

    # Standart format
    tarih_sorgu = f"{ilk_seans[0:4]}-{ilk_seans[5:7]}-{ilk_seans[8:10]}"
    tarih = f"{ilk_seans[8:10]}/{ilk_seans[5:7]}/{ilk_seans[0:4]}"
    saat = ilk_seans[11:16]
    etkinlik_sayfasi = f"https://biletinial.com/tr-tr/muzik/{seo_url}"

    tahmini_sanatci = sanatci_ismi_ayikla(konser_adi_api)
    var_mi, konser_id, kopya = konser_kaydi_var_mi(tahmini_sanatci, tarih_sorgu, plaka, "biletinial")

    if kopya:
        return f"Bilgi: Konser kaydı zaten mevcut, işlem atlandı: {tahmini_sanatci} - {tarih}"

    yatay_resim, fiyat, sanatci_adi, konser_adi_detay = biletinial_detay_getir(seo_url, sehir_ham)
    sanatci_reddedildi = False

    for eleman in kara_liste_sanatcilari:
        turkce_karakter_haritasi = str.maketrans("çğıöşüÇĞIÖŞÜİ", "cgiosuCGIOSUi")
        if eleman.translate(turkce_karakter_haritasi).strip().title() == sanatci_adi.translate(
                turkce_karakter_haritasi).strip().title():
            print(f"Bilgi: Sanatçı kara listede yer alıyor. Kayıt reddedildi: {sanatci_adi}")
            sanatci_reddedildi = True

    cikti = (
        f"---------------------------------------------------------------\n"
        f"Plaka: {plaka}\n"
        f"Tarih: {tarih}\n"
        f"Saat: {saat}\n"
        f"Konser Adı: {konser_adi_detay}\n"
        f"Sanatçı: {sanatci_adi}\n"
        f"Mekan: {mekan_ismi}\n"
        f"Yatay Resim: {yatay_resim}\n"
        f"Veri kaynağı: biletinial\n"
        f"Konser URL'si: {etkinlik_sayfasi}\n"
        f"Başlangıç Fiyatı: {fiyat}\n"
    )

    if not sanatci_reddedildi:
        konser_kaydet(
            plaka=plaka,
            tarih=tarih,
            saat=saat,
            konser_adi=konser_adi_detay,
            sanatci=sanatci_adi,
            mekan=mekan_ismi,
            yatay_resim=yatay_resim,
            veri_kaynagi="biletinial",
            konser_url=etkinlik_sayfasi,
            fiyat=fiyat
        )

    return cikti


def biletinial_ana_islem():
    print("\n--- BİLETİNİAL TARAMASI BAŞLATILDI ---")

    api_url = "https://biletinial.com/List/GetMoreItems"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "X-Requested-With": "XMLHttpRequest"
    }

    tum_konserler_listesi = []
    sayfa = 0

    try:
        print("Bilgi: Sayfalar taranıyor...")
        while True:
            params = {
                "region": "tr-tr",
                "organizerUrl": "muzik",
                "category": [761, 714, 889, 712, 121, 908, 824, 463, 760, 671, 173, 515, 814, 97, 864, 911, 172],
                "minprice": 100,
                "maxprice": 300000,
                "page": sayfa,
                "order": 0
            }

            cevap = requests.get(api_url, params=params, headers=headers).json()
            gelen_konserler = cevap.get("items", [])

            if not gelen_konserler:
                break

            tum_konserler_listesi.extend(gelen_konserler)
            sayfa += 1
            time.sleep(random_waiting_generator())

        if not tum_konserler_listesi:
            print("Uyarı: Konser bulunamadı.")
            return

        print(f"Bilgi: Toplam {len(tum_konserler_listesi)} konser bulundu. İşlem başlatılıyor...")

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            sonuclar = executor.map(biletinial_konser_isleyici, tum_konserler_listesi)
            for cikti in sonuclar:
                if cikti:
                    print(cikti)

        print("-" * 50)
        print("BiletiniAl taraması tamamlandı.")

    except Exception as e:
        print(f"İşlem sırasında hata oluştu: {e}")


# ----------------------------------------------------------------------------------------------------------------------------------------------------------
start_time = time.perf_counter()

gecmis_konserleri_sil()
hafizayi_tazele()
bubilet_verilerini_getir()
biletinial_ana_islem()

passo_basarili = False
deneme_sayisi = 0
while not passo_basarili and deneme_sayisi < 6:
    deneme_sayisi += 1
    try:
        passo_verilerini_getir()
        passo_basarili = True
    except Exception as e:
        print(f"Deneme sayısı: {deneme_sayisi}")
        print(f"Playwright başlatılamadı, tekrar deneniyor. Hata kodu: {e}")

biletix_verilerini_getir()

end_time = time.perf_counter()
execution_time = end_time - start_time

print(f"İşlem {execution_time:.4f} saniyede, {execution_time / 60:.2f} dakikada tamamlandı.")
# ----------------------------------------------------------------------------------------------------------------------------------------------------------
