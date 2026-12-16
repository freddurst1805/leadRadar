"""Message de prise de contact : rédigé par l'agent local quand il tourne, sinon par un modèle fixe.

Règle commune aux deux : ne citer que les défauts réellement constatés par le diagnostic.
"""
from __future__ import annotations

import logging
import re
from typing import Any

log = logging.getLogger("leadradar.prospection.messages")

LANGS = ("fr", "pt", "es", "en")
LANG_NAMES = {"fr": "français", "pt": "portugais du Brésil, naturel", "es": "espagnol", "en": "anglais"}
DEFAULT_LOCALE = {"fr": "fr-FR", "pt": "pt-BR", "es": "es-ES", "en": "en"}

LOCALE_OPTIONS: tuple[dict[str, str], ...] = (
    {"id": "fr-FR", "lang": "fr", "label": "FR · France", "short": "FR"},
    {"id": "fr-CH", "lang": "fr", "label": "FR · Suisse romande", "short": "FR-CH"},
    {"id": "fr-BE", "lang": "fr", "label": "FR · Belgique", "short": "FR-BE"},
    {"id": "fr-CA", "lang": "fr", "label": "FR · Québec", "short": "FR-CA"},
    {"id": "pt-BR", "lang": "pt", "label": "PT · Brésil", "short": "PT-BR"},
    {"id": "pt-PT", "lang": "pt", "label": "PT · Portugal", "short": "PT-PT"},
    {"id": "es-ES", "lang": "es", "label": "ES · Espagne", "short": "ES"},
    {"id": "es-LATAM", "lang": "es", "label": "ES · Amérique latine", "short": "ES-LA"},
    {"id": "en", "lang": "en", "label": "EN · Anglais", "short": "EN"},
)
LOCALES = tuple(o["id"] for o in LOCALE_OPTIONS)

LOCALE_PROMPT_NAMES: dict[str, str] = {
    "fr-FR": "français (France), naturel et professionnel",
    "fr-CH": "français (Suisse romande), sobre, poli et professionnel",
    "fr-BE": "français (Belgique), naturel et professionnel",
    "fr-CA": "français (Québec), naturel et professionnel (évite les tournures trop parisiennes ; « courriel » plutôt qu'« e-mail »)",
    "pt-BR": "portugais du Brésil, naturel",
    "pt-PT": "portugais européen (Portugal), naturel, vouvoiement professionnel, sans brésilianismes (telemóvel, alojamento, sénior, loja online, corrigir)",
    "es-ES": "espagnol d'Espagne, naturel et professionnel (móvil, sitio web, tienda online, correo electrónico)",
    "es-LATAM": "espagnol d'Amérique latine (Chili / Cône Sud), naturel et professionnel (celular, sitio web, tienda en línea, trato de usted/ustedes)",
    "en": "anglais, naturel et professionnel",
}


def resolve_locale(lang: str = "", locale: str = "") -> tuple[str, str]:
    """Normalise `(lang, locale)` vers un couple valide."""
    loc = (locale or "").strip()
    if loc in LOCALES:
        return loc.split("-", 1)[0], loc
    base = (lang or "").strip().lower()
    if base in LOCALES:
        return base.split("-", 1)[0], base
    if base not in LANGS:
        base = "fr"
    return base, DEFAULT_LOCALE[base]


def _pick(table: dict[str, str], lang: str, locale: str, overrides: dict[str, str] | None = None) -> str:
    if overrides and locale in overrides:
        return overrides[locale]
    return table.get(lang, table["fr"])

# Défauts trop mineurs pour ouvrir un message à eux seuls.
WEAK_CODES = {"no_title", "no_description", "mixed_content", "stale_copyright", "no_https_redirect"}
# Plateformes de réservation : l'argument de la commission économisée s'applique.
BOOKING_PLATFORMS = {"Booking", "Airbnb", "Expedia", "Hotels.com", "Tripadvisor", "Decolar", "TheFork", "iFood", "Uber Eats", "Deliveroo", "Rappi"}

# Une phrase par défaut et par langue, à placer après « j'ai remarqué que ».
PHRASES: dict[str, dict[str, str]] = {
    "cert_expired": {
        "fr": "son certificat de sécurité a expiré{since} : les navigateurs affichent un avertissement « site non sécurisé » à vos visiteurs avant même qu'ils voient la page",
        "pt": "o certificado de segurança expirou{since}: os navegadores mostram um aviso de « site não seguro » aos visitantes antes mesmo de abrirem a página",
        "es": "su certificado de seguridad ha caducado{since}: los navegadores muestran un aviso de « sitio no seguro » a sus visitantes antes de que vean la página",
        "en": "its security certificate expired{since}: browsers show a \"not secure\" warning to your visitors before they even see the page",
    },
    "cert_mismatch": {
        "fr": "son certificat de sécurité ne correspond pas à l'adresse du site : les navigateurs affichent un avertissement à vos visiteurs avant même qu'ils voient la page",
        "pt": "o certificado de segurança não corresponde ao endereço do site: os navegadores mostram um aviso aos visitantes antes mesmo de abrirem a página",
        "es": "su certificado de seguridad no corresponde a la dirección del sitio: los navegadores muestran un aviso a sus visitantes antes de que vean la página",
        "en": "its security certificate does not match the site's address: browsers show a warning to your visitors before they even see the page",
    },
    "cert_untrusted": {
        "fr": "son certificat de sécurité n'est pas reconnu par les navigateurs, qui affichent un avertissement à vos visiteurs avant même qu'ils voient la page",
        "pt": "o certificado de segurança não é reconhecido pelos navegadores, que mostram um aviso aos visitantes antes mesmo de abrirem a página",
        "es": "su certificado de seguridad no es reconocido por los navegadores, que muestran un aviso a sus visitantes antes de que vean la página",
        "en": "its security certificate is not recognised by browsers, which show a warning to your visitors before they even see the page",
    },
    "cert_expiring": {
        "fr": "son certificat de sécurité expire dans {days} jour(s) : sans renouvellement, les navigateurs afficheront un avertissement à vos visiteurs",
        "pt": "o certificado de segurança expira em {days} dia(s): sem renovação, os navegadores vão mostrar um aviso aos visitantes",
        "es": "su certificado de seguridad caduca en {days} día(s): si no se renueva, los navegadores mostrarán un aviso a sus visitantes",
        "en": "its security certificate expires in {days} day(s): if it is not renewed, browsers will show a warning to your visitors",
    },
    "no_https": {
        "fr": "il n'a pas de connexion sécurisée : les navigateurs affichent « Non sécurisé » à côté de votre adresse",
        "pt": "ele não tem conexão segura: os navegadores mostram « Não seguro » ao lado do endereço",
        "es": "no tiene conexión segura: los navegadores muestran « No seguro » junto a su dirección",
        "en": "it has no secure connection: browsers show \"Not secure\" next to your address",
    },
    "no_https_redirect": {
        "fr": "l'ancienne version non sécurisée reste accessible, sans renvoi automatique vers la version sécurisée",
        "pt": "a versão antiga sem segurança continua acessível, sem redirecionamento automático para a versão segura",
        "es": "la versión antigua sin seguridad sigue accesible, sin redirección automática a la versión segura",
        "en": "the old non-secure version is still reachable, with no automatic redirect to the secure one",
    },
    "not_mobile": {
        "fr": "il n'est pas adapté aux téléphones : il faut zoomer pour lire, alors que beaucoup de visiteurs arrivent aujourd'hui depuis leur mobile",
        "pt": "ele não está adaptado para celular: é preciso dar zoom para ler, e hoje muitos visitantes chegam pelo celular",
        "es": "no está adaptado a los móviles: hay que hacer zoom para leer, y hoy muchos visitantes llegan desde el teléfono",
        "en": "it is not adapted to phones: visitors have to zoom to read, while many of them now come from a mobile",
    },
    "php_errors": {
        "fr": "des messages d'erreur techniques s'affichent au milieu de la page",
        "pt": "mensagens de erro técnicas aparecem no meio da página",
        "es": "aparecen mensajes de error técnicos en medio de la página",
        "en": "technical error messages are displayed in the middle of the page",
    },
    "db_error": {
        "fr": "il affiche une erreur de base de données à la place de la page d'accueil",
        "pt": "ele mostra um erro de banco de dados no lugar da página inicial",
        "es": "muestra un error de base de datos en lugar de la página de inicio",
        "en": "it shows a database error instead of the home page",
    },
    "placeholder": {
        "fr": "la page d'accueil est vide ou affiche une page par défaut",
        "pt": "a página inicial está vazia ou mostra uma página padrão",
        "es": "la página de inicio está vacía o muestra una página por defecto",
        "en": "the home page is empty or shows a default page",
    },
    "unreachable": {
        "fr": "il ne répond plus : la page ne s'ouvre pas",
        "pt": "ele não responde mais: a página não abre",
        "es": "ya no responde: la página no se abre",
        "en": "it no longer responds: the page does not open",
    },
    "http_error": {
        "fr": "la page d'accueil renvoie une erreur ({status})",
        "pt": "a página inicial retorna um erro ({status})",
        "es": "la página de inicio devuelve un error ({status})",
        "en": "the home page returns an error ({status})",
    },
    "cms_outdated": {
        "fr": "il tourne avec une version ancienne de {cms} ({version}{latest}) : les mises à jour ne sont plus faites, ce qui l'expose aux failles déjà connues",
        "pt": "ele usa uma versão antiga do {cms} ({version}{latest}): as atualizações não estão sendo feitas, o que o deixa exposto a falhas já conhecidas",
        "es": "funciona con una versión antigua de {cms} ({version}{latest}): las actualizaciones no se están haciendo, lo que lo deja expuesto a fallos ya conocidos",
        "en": "it runs an old version of {cms} ({version}{latest}): updates are no longer being applied, which leaves it exposed to known flaws",
    },
    "php_outdated": {
        "fr": "le serveur utilise une version de PHP ({version}) qui ne reçoit plus de correctifs de sécurité",
        "pt": "o servidor usa uma versão do PHP ({version}) que não recebe mais correções de segurança",
        "es": "el servidor usa una versión de PHP ({version}) que ya no recibe correcciones de seguridad",
        "en": "the server uses a PHP version ({version}) that no longer receives security fixes",
    },
    "slow": {
        "fr": "la page met environ {seconds} secondes avant de commencer à s'afficher",
        "pt": "a página leva cerca de {seconds} segundos para começar a aparecer",
        "es": "la página tarda unos {seconds} segundos en empezar a mostrarse",
        "en": "the page takes about {seconds} seconds before it starts to display",
    },
    "mixed_content": {
        "fr": "certaines images ne sont pas chargées de façon sécurisée, ce qui peut faire disparaître le cadenas du navigateur",
        "pt": "algumas imagens não são carregadas de forma segura, o que pode fazer o cadeado do navegador desaparecer",
        "es": "algunas imágenes no se cargan de forma segura, lo que puede hacer desaparecer el candado del navegador",
        "en": "some images are not loaded securely, which can make the browser padlock disappear",
    },
    "stale_copyright": {
        "fr": "le bas de page affiche encore {year}, ce qui donne l'impression d'un site à l'abandon",
        "pt": "o rodapé ainda mostra {year}, o que dá a impressão de um site abandonado",
        "es": "el pie de página sigue mostrando {year}, lo que da la impresión de un sitio abandonado",
        "en": "the footer still shows {year}, which makes the site look abandoned",
    },
    "no_description": {
        "fr": "il lui manque la description qui s'affiche dans les résultats Google",
        "pt": "falta a descrição que aparece nos resultados do Google",
        "es": "le falta la descripción que aparece en los resultados de Google",
        "en": "it is missing the description shown in Google results",
    },
    "no_title": {
        "fr": "la page n'a pas de titre, ni dans l'onglet du navigateur ni dans Google",
        "pt": "a página não tem título, nem na aba do navegador nem no Google",
        "es": "la página no tiene título, ni en la pestaña del navegador ni en Google",
        "en": "the page has no title, neither in the browser tab nor in Google",
    },
}

SINCE = {"fr": " depuis {n} jour(s)", "pt": " há {n} dia(s)", "es": " hace {n} día(s)", "en": " {n} day(s) ago"}
LATEST = {"fr": ", la version actuelle est la {v}", "pt": ", a versão atual é a {v}", "es": ", la versión actual es la {v}", "en": ", the current version is {v}"}

TEMPLATES: dict[str, dict[str, str]] = {
    "defects": {
        "fr": "Bonjour,\n\nEn visitant le site de {name}, j'ai remarqué que {first}.{second}\n\nJe suis développeur web indépendant. Je peux corriger cela rapidement, et je propose aussi un forfait de maintenance (mises à jour, sauvegardes, sécurité) pour éviter que ce genre de problème revienne.\n\nVoulez-vous que je vous envoie le détail ?",
        "pt": "Olá,\n\nVisitando o site de {name}, notei que {first}.{second}\n\nSou desenvolvedor web independente. Posso corrigir isso rapidamente, e também ofereço um plano de manutenção (atualizações, backups, segurança) para evitar que esse tipo de problema volte.\n\nPosso enviar os detalhes?",
        "es": "Hola,\n\nAl visitar el sitio de {name}, noté que {first}.{second}\n\nSoy desarrollador web independiente. Puedo corregirlo rápidamente, y también ofrezco un plan de mantenimiento (actualizaciones, copias de seguridad, seguridad) para evitar que este tipo de problema vuelva.\n\n¿Quiere que le envíe los detalles?",
        "en": "Hello,\n\nWhile visiting the {name} website, I noticed that {first}.{second}\n\nI am an independent web developer. I can fix this quickly, and I also offer a maintenance plan (updates, backups, security) so this kind of problem does not come back.\n\nWould you like me to send you the details?",
    },
    "second": {
        "fr": " J'ai aussi vu que {second}.",
        "pt": " Também vi que {second}.",
        "es": " También vi que {second}.",
        "en": " I also saw that {second}.",
    },
    "social_only": {
        "fr": "Bonjour,\n\nEn cherchant {name} sur internet, j'ai vu que vous n'avez pas de site à vous, seulement une page {platform}.\n\nJe suis développeur web indépendant. Je crée des sites simples pour les commerces à petit prix{price}, puis je m'occupe de tout pour une mensualité légère{monthly} : hébergement, mises à jour, sauvegardes et petites modifications. L'engagement est d'un an, et les travaux plus importants (nouvelle page, refonte) sont chiffrés à part, seulement si vous en avez besoin. Vos clients vous trouvent sur Google et vous ne dépendez plus d'une plateforme{commission}.\n\nVoulez-vous que je vous montre un exemple ?",
        "pt": "Olá,\n\nProcurando {name} na internet, vi que vocês não têm um site próprio, apenas uma página no {platform}.\n\nSou desenvolvedor web independente. Crio sites simples para comércios por um valor baixo{price}, e depois cuido de tudo por uma mensalidade leve{monthly}: hospedagem, atualizações, backups e pequenas alterações. O contrato é de um ano, e trabalhos maiores (nova página, reformulação) são orçados à parte, só se vocês precisarem. Seus clientes encontram vocês no Google e vocês deixam de depender de uma plataforma{commission}.\n\nPosso mostrar um exemplo?",
        "es": "Hola,\n\nBuscando {name} en internet, vi que no tienen un sitio propio, solo una página en {platform}.\n\nSoy desarrollador web independiente. Creo sitios sencillos para comercios por un precio bajo{price}, y después me encargo de todo por una mensualidad ligera{monthly}: alojamiento, actualizaciones, copias de seguridad y pequeños cambios. El contrato es de un año, y los trabajos más grandes (nueva página, rediseño) se presupuestan aparte, solo si los necesitan. Sus clientes los encuentran en Google y dejan de depender de una plataforma{commission}.\n\n¿Quiere que le muestre un ejemplo?",
        "en": "Hello,\n\nWhile looking for {name} online, I saw that you do not have a website of your own, only a {platform} page.\n\nI am an independent web developer. I build simple websites for local businesses at a low price{price}, then look after everything for a small monthly fee{monthly}: hosting, updates, backups and small changes. The contract runs for one year, and larger jobs (a new page, a redesign) are quoted separately, only if you need them. Your customers find you on Google and you no longer depend on a platform{commission}.\n\nWould you like to see an example?",
    },
    "no_site": {
        "fr": "Bonjour,\n\nEn cherchant {name} sur internet, je n'ai pas trouvé de site à votre nom.\n\nJe suis développeur web indépendant. Je crée des sites simples pour les commerces à petit prix{price}, puis je m'occupe de tout pour une mensualité légère{monthly} : hébergement, mises à jour, sauvegardes et petites modifications. L'engagement est d'un an, et les travaux plus importants (nouvelle page, refonte) sont chiffrés à part, seulement si vous en avez besoin.\n\nVoulez-vous que je vous montre un exemple ?",
        "pt": "Olá,\n\nProcurando {name} na internet, não encontrei um site de vocês.\n\nSou desenvolvedor web independente. Crio sites simples para comércios por um valor baixo{price}, e depois cuido de tudo por uma mensalidade leve{monthly}: hospedagem, atualizações, backups e pequenas alterações. O contrato é de um ano, e trabalhos maiores (nova página, reformulação) são orçados à parte, só se vocês precisarem.\n\nPosso mostrar um exemplo?",
        "es": "Hola,\n\nBuscando {name} en internet, no encontré un sitio a su nombre.\n\nSoy desarrollador web independiente. Creo sitios sencillos para comercios por un precio bajo{price}, y después me encargo de todo por una mensualidad ligera{monthly}: alojamiento, actualizaciones, copias de seguridad y pequeños cambios. El contrato es de un año, y los trabajos más grandes (nueva página, rediseño) se presupuestan aparte, solo si los necesitan.\n\n¿Quiere que le muestre un ejemplo?",
        "en": "Hello,\n\nWhile looking for {name} online, I could not find a website in your name.\n\nI am an independent web developer. I build simple websites for local businesses at a low price{price}, then look after everything for a small monthly fee{monthly}: hosting, updates, backups and small changes. The contract runs for one year, and larger jobs (a new page, a redesign) are quoted separately, only if you need them.\n\nWould you like to see an example?",
    },
}

# Agences web : proposition de renfort en marque blanche. {hook} = une phrase tirée de ce que leur site montre.
AGENCY_KINDS = ("agency", "not_agency")
AGENCY_TEMPLATES: dict[str, str] = {
    "fr": "Bonjour,\n\n{hook}\n\nJe suis développeur web senior indépendant, avec 20 ans de métier : WordPress et WooCommerce d'abord, mais aussi PHP, JavaScript, SEO technique, sécurité et performance. Je travaille en marque blanche pour des agences, quand la charge déborde ou qu'un projet demande du sur-mesure : thème ou extension spécifique, site à réparer, à sécuriser ou à accélérer.\n\nJe suis français, basé en Amérique du Sud, et je travaille aux heures de bureau européennes. Mes réalisations sont sur mon site.\n\nVous arrive-t-il d'avoir besoin de ce type de renfort ?",
    "pt": "Olá,\n\n{hook}\n\nSou desenvolvedor web sênior independente, com 20 anos de experiência: WordPress e WooCommerce em primeiro lugar, mas também PHP, JavaScript, SEO técnico, segurança e performance. Trabalho em white-label para agências quando a demanda aperta ou um projeto pede algo sob medida: tema ou plugin específico, site para consertar, proteger ou acelerar.\n\nSou francês e moro na América do Sul. Meus trabalhos estão no meu site.\n\nVocês costumam precisar desse tipo de reforço?",
    "es": "Hola,\n\n{hook}\n\nSoy desarrollador web senior independiente, con 20 años de experiencia: WordPress y WooCommerce ante todo, pero también PHP, JavaScript, SEO técnico, seguridad y rendimiento. Trabajo en marca blanca para agencias cuando la carga de trabajo se desborda o un proyecto necesita algo a medida: un tema o plugin específico, un sitio que reparar, asegurar o acelerar.\n\nSoy francés y vivo en Sudamérica (UTC-3). Mis trabajos están en mi sitio.\n\n¿Les sería útil contar con este tipo de apoyo?",
    "en": "Hello,\n\n{hook}\n\nI am a senior freelance web developer with 20 years of experience: WordPress and WooCommerce first, but also PHP, JavaScript, technical SEO, security and performance. I work white-label for agencies when the workload overflows or a project needs custom work: a bespoke theme or plugin, a site to fix, secure or speed up.\n\nI am French, based in South America, and I work European office hours. My work is on my website.\n\nDo you ever need this kind of extra help?",
}
AGENCY_HOOKS: dict[str, dict[str, str]] = {
    "wp_text": {
        "fr": "J'ai vu que {name} travaille sur des sites WordPress.",
        "pt": "Vi que a {name} trabalha com sites WordPress.",
        "es": "Vi que {name} trabaja con sitios WordPress.",
        "en": "I saw that {name} works on WordPress sites.",
    },
    "wp_own": {
        "fr": "J'ai vu que le site de {name} tourne sous WordPress, qui est aussi mon outil principal.",
        "pt": "Vi que o site da {name} roda em WordPress, que também é minha ferramenta principal.",
        "es": "Vi que el sitio de {name} funciona con WordPress, que también es mi herramienta principal.",
        "en": "I saw that the {name} website runs on WordPress, which is also my main tool.",
    },
    "shop": {
        "fr": "J'ai vu que {name} travaille sur des boutiques en ligne.",
        "pt": "Vi que a {name} trabalha com lojas virtuais.",
        "es": "Vi que {name} trabaja con tiendas en línea.",
        "en": "I saw that {name} works on online shops.",
    },
    "default": {
        "fr": "J'ai découvert {name} en cherchant des agences web avec qui travailler.",
        "pt": "Conheci a {name} procurando agências web para trabalhar junto.",
        "es": "Conocí {name} buscando agencias web con las que trabajar.",
        "en": "I came across {name} while looking for web agencies to work with.",
    },
}


SHOP_PLATFORMS = ("shopify", "prestashop", "magento")


def agency_hook_key(prospect: dict[str, Any]) -> str:
    """Quelle phrase d'accroche : seulement ce que le site de l'agence montre vraiment."""
    audit = prospect.get("audit") or {}
    info = audit.get("agency") or prospect.get("agency") or {}
    specialties = set(info.get("specialties") or [])
    # Une agence qui se présente comme spécialiste Shopify, PrestaShop ou Magento ne cite souvent WordPress que pour
    # s'en démarquer (« passer de WooCommerce à Shopify ») : on lui parle de boutiques en ligne.
    headline = f"{audit.get('title') or ''} {audit.get('description') or ''}".lower()
    if any(p in headline for p in SHOP_PLATFORMS) and not any(p in headline for p in ("wordpress", "woocommerce")):
        return "shop"
    if "WordPress" in specialties or "WooCommerce" in specialties:
        return "wp_text"
    if info.get("own_cms") == "WordPress":
        return "wp_own"
    if specialties & {"PrestaShop", "Shopify", "Magento"}:  # « e-commerce » seul : souvent une agence SEO qui en parle
        return "shop"
    return "default"


# Prix facultatifs (réglages de l'outil) : cités entre parenthèses quand ils sont renseignés.
MONTHLY = {"fr": " ({v} par mois)", "pt": " ({v} por mês)", "es": " ({v} al mes)", "en": " ({v} a month)"}

# Objet de l'e-mail : le nom du commerce d'abord, pour qu'il se reconnaisse dans sa boîte de réception.
SUBJECTS: dict[str, dict[str, str]] = {
    "defects": {
        "fr": "{name} : un problème sur votre site",
        "pt": "{name}: um problema no site de vocês",
        "es": "{name}: un problema en su sitio web",
        "en": "{name}: an issue on your website",
    },
    "agency_wp": {
        "fr": "Développeur WordPress senior en renfort pour {name}",
        "pt": "Desenvolvedor WordPress sênior para a {name}",
        "es": "Desarrollador WordPress senior de apoyo para {name}",
        "en": "Senior WordPress developer available for {name}",
    },
    "agency": {
        "fr": "Développeur web senior en renfort pour {name}",
        "pt": "Desenvolvedor web sênior para a {name}",
        "es": "Desarrollador web senior de apoyo para {name}",
        "en": "Senior web developer available for {name}",
    },
    "new_site": {
        "fr": "{name} : un site internet à vous",
        "pt": "{name}: um site próprio para vocês",
        "es": "{name}: un sitio web propio",
        "en": "{name}: a website of your own",
    },
}

COMMISSION = {
    "fr": ", ni de sa commission sur chaque réservation",
    "pt": ", nem da comissão dela em cada reserva",
    "es": ", ni de su comisión en cada reserva",
    "en": ", or on its commission on every booking",
}

# Surcharges régionales : seules les formulations qui diffèrent vraiment de la langue de base.
PHRASES_LOCALE: dict[str, dict[str, str]] = {
    "cert_expired": {
        "es-LATAM": "su certificado de seguridad venció{since}: los navegadores muestran un aviso de « sitio no seguro » a sus visitantes antes de que vean la página",
    },
    "cert_expiring": {
        "es-LATAM": "su certificado de seguridad vence en {days} día(s): si no se renueva, los navegadores mostrarán un aviso a sus visitantes",
    },
    "no_https": {
        "pt-PT": "não tem ligação segura: os navegadores mostram « Não seguro » junto ao endereço",
    },
    "no_https_redirect": {
        "pt-PT": "a versão antiga sem segurança continua acessível, sem redirecionamento automático para a versão segura",
    },
    "not_mobile": {
        "pt-PT": "não está adaptado a telemóveis: é preciso fazer zoom para ler, quando hoje muitos visitantes chegam pelo telemóvel",
        "es-LATAM": "no está adaptado a celulares: hay que hacer zoom para leer, y hoy muchos visitantes llegan desde el teléfono",
    },
    "php_errors": {
        "pt-PT": "surgem mensagens de erro técnicas no meio da página",
    },
    "db_error": {
        "pt-PT": "apresenta um erro de base de dados em vez da página inicial",
    },
    "placeholder": {
        "pt-PT": "a página inicial está vazia ou apresenta uma página predefinida",
    },
    "unreachable": {
        "pt-PT": "deixou de responder: a página não abre",
    },
    "cms_outdated": {
        "pt-PT": "utiliza uma versão antiga do {cms} ({version}{latest}): as atualizações deixaram de ser feitas, o que o expõe a falhas já conhecidas",
    },
    "mixed_content": {
        "pt-PT": "algumas imagens não são carregadas de forma segura, o que pode fazer desaparecer o cadeado do navegador",
    },
    "no_title": {
        "pt-PT": "a página não tem título, nem no separador do navegador nem no Google",
    },
}

TEMPLATES_LOCALE: dict[str, dict[str, str]] = {
    "defects": {
        "pt-PT": "Olá,\n\nAo visitar o site de {name}, notei que {first}.{second}\n\nSou programador web independente. Posso corrigir isto rapidamente e também proponho um plano de manutenção (atualizações, cópias de segurança, segurança) para evitar que este tipo de problema volte a acontecer.\n\nGostaria que lhe enviasse os detalhes?",
    },
    "social_only": {
        "pt-PT": "Olá,\n\nAo procurar {name} na internet, vi que ainda não têm um site próprio, apenas uma página no {platform}.\n\nSou programador web independente. Crio sites simples para empresas a um valor acessível{price}, e depois trato de tudo por uma mensalidade reduzida{monthly}: alojamento, atualizações, cópias de segurança e pequenas alterações. A fidelização é de um ano, e trabalhos maiores (nova página, remodelação) são orçamentados à parte, apenas se precisarem. Os clientes encontram-vos no Google e deixam de depender de uma plataforma{commission}.\n\nGostaria que lhe mostrasse um exemplo?",
    },
    "no_site": {
        "pt-PT": "Olá,\n\nAo procurar {name} na internet, não encontrei um site em vosso nome.\n\nSou programador web independente. Crio sites simples para empresas a um valor acessível{price}, e depois trato de tudo por uma mensalidade reduzida{monthly}: alojamento, atualizações, cópias de segurança e pequenas alterações. A fidelização é de um ano, e trabalhos maiores (nova página, remodelação) são orçamentados à parte, apenas se precisarem.\n\nGostaria que lhe mostrasse um exemplo?",
    },
}

AGENCY_TEMPLATES_LOCALE: dict[str, str] = {
    "fr-CA": "Bonjour,\n\n{hook}\n\nJe suis développeur web senior indépendant, avec 20 ans de métier : WordPress et WooCommerce d'abord, mais aussi PHP, JavaScript, SEO technique, sécurité et performance. Je travaille en marque blanche pour des agences, quand la charge déborde ou qu'un projet demande du sur-mesure : thème ou extension spécifique, site à réparer, à sécuriser ou à accélérer.\n\nJe suis francophone, basé en Amérique du Sud (UTC-3, à 1 ou 2 heures d'écart avec le Québec). Mes réalisations sont sur mon site.\n\nVous arrive-t-il d'avoir besoin de ce type de renfort ?",
    "pt-PT": "Olá,\n\n{hook}\n\nSou programador web sénior independente, com 20 anos de experiência: WordPress e WooCommerce em primeiro lugar, mas também PHP, JavaScript, SEO técnico, segurança e desempenho. Trabalho em marca branca para agências quando a carga aumenta ou um projeto exige desenvolvimento à medida: tema ou plugin específico, site para corrigir, proteger ou acelerar.\n\nSou francês, baseado na América do Sul, e trabalho em horário de expediente europeu. Os meus trabalhos estão no meu site.\n\nCostumam precisar deste tipo de reforço?",
    "es-ES": "Hola,\n\n{hook}\n\nSoy desarrollador web senior independiente, con 20 años de experiencia: WordPress y WooCommerce ante todo, pero también PHP, JavaScript, SEO técnico, seguridad y rendimiento. Trabajo en marca blanca para agencias cuando la carga de trabajo se desborda o un proyecto necesita algo a medida: un tema o plugin específico, una web que reparar, asegurar o acelerar.\n\nSoy francés, vivo en Sudamérica y trabajo en horario de oficina europeo. Mis trabajos están en mi web.\n\n¿Les sería útil contar con este tipo de apoyo?",
}

AGENCY_HOOKS_LOCALE: dict[str, dict[str, str]] = {
    "wp_own": {"pt-PT": "Vi que o site da {name} funciona em WordPress, que também é a minha ferramenta principal."},
    "shop": {
        "pt-PT": "Vi que a {name} desenvolve lojas online.",
        "es-ES": "Vi que {name} trabaja con tiendas online.",
    },
    "default": {"pt-PT": "Conheci a {name} ao procurar agências web com quem colaborar."},
}

SUBJECTS_LOCALE: dict[str, dict[str, str]] = {
    "defects": {"pt-PT": "{name}: um problema no vosso site"},
    "new_site": {"pt-PT": "{name}: um site próprio"},
    "agency_wp": {"pt-PT": "Programador WordPress sénior em reforço para a {name}"},
    "agency": {"pt-PT": "Programador web sénior em reforço para a {name}"},
}


def defect_phrase(defect: dict[str, Any], lang: str, locale: str = "") -> str:
    """Phrase décrivant un défaut dans la langue demandée (vide si le défaut n'a pas de formulation)."""
    code = defect.get("code") or ""
    table = PHRASES.get(code)
    if not table:
        return ""
    lang, locale = resolve_locale(lang, locale)
    p = dict(defect.get("params") or {})
    since = SINCE[lang].format(n=p["days"]) if code == "cert_expired" and p.get("days") else ""
    latest = LATEST[lang].format(v=p["latest"]) if p.get("latest") else ""
    seconds = p.get("seconds", "")
    if isinstance(seconds, float):
        seconds = str(int(round(seconds))) if seconds >= 3 else str(seconds).replace(".", "," if lang != "en" else ".")
    values = {
        "since": since, "latest": latest, "days": p.get("days", ""), "status": p.get("status", ""),
        "cms": p.get("cms", ""), "version": p.get("version", ""), "seconds": seconds, "year": p.get("year", ""),
    }
    text = _pick(table, lang, locale, PHRASES_LOCALE.get(code)).format(**values)
    # Accord du pluriel : « 1 jour », « 267 jours » (les modèles écrivent « jour(s) »).
    return text.replace("(s)", "" if p.get("days") == 1 else "s")


def pick_defects(defects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Les un ou deux défauts qui méritent d'être cités : les plus graves, les plus visibles d'abord."""
    usable = [d for d in defects if d.get("code") in PHRASES]
    strong = [d for d in usable if d["code"] not in WEAK_CODES]
    ordered = sorted(strong, key=lambda d: -int(d.get("severity", 1))) or sorted(usable, key=lambda d: -int(d.get("severity", 1)))
    return ordered[:2]


def subject_line(prospect: dict[str, Any], lang: str, locale: str = "") -> str:
    """Objet proposé pour l'e-mail."""
    lang, locale = resolve_locale(lang, locale or prospect.get("locale") or "")
    name = prospect.get("name") or prospect.get("host_key") or ""
    kind = prospect.get("kind") or "site"
    if kind in AGENCY_KINDS:
        key = "agency_wp" if agency_hook_key(prospect) in ("wp_text", "wp_own") else "agency"
    else:
        key = "new_site" if kind in ("presence_only", "no_site") else "defects"
    return _pick(SUBJECTS[key], lang, locale, SUBJECTS_LOCALE.get(key)).format(name=name)


def _price_slots(prices: dict[str, str] | None, lang: str) -> dict[str, str]:
    site = ((prices or {}).get("site") or "").strip()
    monthly = ((prices or {}).get("monthly") or "").strip()
    return {"price": f" ({site})" if site else "", "monthly": MONTHLY[lang].format(v=monthly) if monthly else ""}


def template_message(prospect: dict[str, Any], lang: str, signature: str = "", prices: dict[str, str] | None = None, locale: str = "") -> str:
    """Message à partir du modèle fixe. Vide quand il n'y a rien de sérieux à signaler."""
    lang, locale = resolve_locale(lang, locale or prospect.get("locale") or "")
    slots = _price_slots(prices, lang)
    name = prospect.get("name") or prospect.get("host_key") or ""
    kind = prospect.get("kind") or "site"
    audit = prospect.get("audit") or {}
    defects = prospect.get("defects") or []

    if kind == "not_agency":
        return ""
    if kind == "agency":
        in_text = name
        if lang == "fr" and name.lower().startswith("agence "):
            in_text = "l'" + name  # « que l'Agence KN », plutôt que « qu'Agence KN »
        hkey = agency_hook_key(prospect)
        hook = _pick(AGENCY_HOOKS[hkey], lang, locale, AGENCY_HOOKS_LOCALE.get(hkey)).format(name=in_text)
        if lang == "fr":  # « que Amen » → « qu'Amen », « de Ekino » → « d'Ekino »
            hook = re.sub(r"\b(qu|d)e (?=[AEIOUYÉÈÊÀÂÎÔaeiouyéèêàâîô])", r"\1'", hook)
            hook = re.sub(r"\bde Le ", "du ", hook)  # « le site du Studio Culotté »
            hook = re.sub(r"\bde Les ", "des ", hook)  # « le site des éleveurs de marques »
        body = _pick(AGENCY_TEMPLATES, lang, locale, AGENCY_TEMPLATES_LOCALE).format(hook=hook)
    elif kind == "presence_only":
        platform = audit.get("platform") or "internet"
        commission = COMMISSION[lang] if platform in BOOKING_PLATFORMS else ""
        body = _pick(TEMPLATES["social_only"], lang, locale, TEMPLATES_LOCALE.get("social_only")).format(name=name, platform=platform, commission=commission, **slots)
    elif kind == "no_site":
        body = _pick(TEMPLATES["no_site"], lang, locale, TEMPLATES_LOCALE.get("no_site")).format(name=name, **slots)
    else:
        chosen = pick_defects(defects)
        if not chosen:
            return ""
        first = defect_phrase(chosen[0], lang, locale)
        second = TEMPLATES["second"][lang].format(second=defect_phrase(chosen[1], lang, locale)) if len(chosen) > 1 else ""
        body = _pick(TEMPLATES["defects"], lang, locale, TEMPLATES_LOCALE.get("defects")).format(name=name, first=first, second=second)
        if lang == "fr":
            body = body.replace(" que il ", " qu'il ")  # élision devant « il tourne », « il n'a pas »…
    sig = (signature or "").strip()
    return body + ("\n\n" + sig if sig else "")


def ai_message(client: Any, prospect: dict[str, Any], lang: str, signature: str = "", profile: str = "",
               prices: dict[str, str] | None = None, locale: str = "") -> str:
    """Message rédigé par l'agent local (client compatible OpenAI de LeadRadar). Lève en cas d'échec."""
    lang, locale = resolve_locale(lang, locale or prospect.get("locale") or "")
    kind = prospect.get("kind") or "site"
    audit = prospect.get("audit") or {}
    defects = prospect.get("defects") or []
    chosen = pick_defects(defects)

    site_price = ((prices or {}).get("site") or "").strip()
    monthly_price = ((prices or {}).get("monthly") or "").strip()
    new_site_offer = (
        "Création d'un site simple à petit prix" + (f" ({site_price})" if site_price else "")
        + ", puis une mensualité légère" + (f" ({monthly_price} par mois)" if monthly_price else "")
        + " qui couvre l'hébergement, les mises à jour, les sauvegardes et les petites modifications. "
        "Engagement d'un an. Les travaux plus importants (nouvelle page, refonte) sont chiffrés à part, seulement si le client en a besoin. "
        "Ne cite aucun prix qui n'est pas écrit ici."
    )
    if kind in AGENCY_KINDS:
        if kind == "not_agency":
            raise ValueError("Ce n'est pas une agence web")
        return _ai_agency_message(client, prospect, lang, signature, profile, locale=locale)
    if kind == "presence_only":
        situation = f"Le commerce n'a pas de site à lui, seulement une page {audit.get('platform') or 'sur une plateforme'}."
        offer = new_site_offer
        if (audit.get("platform") or "") in BOOKING_PLATFORMS:
            offer += " Argument possible : ne plus verser de commission à la plateforme sur les réservations directes."
    elif kind == "no_site":
        situation = "Aucun site trouvé au nom du commerce."
        offer = new_site_offer
    else:
        if not chosen:
            raise ValueError("Aucun défaut sérieux à signaler")
        lines = [f"- {d.get('label') or d.get('code')} : {d.get('detail') or ''}".strip() for d in chosen]
        situation = "Défauts constatés sur le site (ne cite que ceux-ci, sans en inventer) :\n" + "\n".join(lines)
        offer = "Correction rapide du défaut, puis forfait de maintenance mensuel (mises à jour, sauvegardes, sécurité)."

    system = (
        "Tu rédiges un premier message de prise de contact pour un développeur web indépendant qui écrit à un petit "
        "commerce qui n'a rien demandé. Le message doit être humain, court et honnête.\n"
        "Règles strictes :\n"
        "- 60 à 120 mots, sans titre, sans liste à puces, sans émoji.\n"
        "- Commence par une salutation simple, puis le constat précis, en mots de tous les jours (pas de jargon technique).\n"
        "- Ne cite QUE les faits fournis. N'invente ni chiffre, ni statistique, ni client, ni prix, ni délai.\n"
        "- Aucune pression, aucune urgence artificielle, aucune formule creuse.\n"
        "- Termine par UNE seule question simple.\n"
        "- N'ajoute pas de signature : elle sera ajoutée après.\n"
        "Retourne uniquement le texte du message."
    )
    user = (
        f"Langue du message : {LOCALE_PROMPT_NAMES.get(locale, LANG_NAMES[lang])}\n"
        f"Commerce : {prospect.get('name')}\n"
        f"Activité : {prospect.get('trade') or 'non précisée'}\n"
        f"Lieu : {prospect.get('place') or 'non précisé'}\n"
        f"Titre de leur page : {audit.get('title') or 'inconnu'}\n"
        f"Leur description : {(audit.get('description') or 'inconnue')[:240]}\n\n"
        f"{situation}\n\n"
        f"Ce que je propose : {offer}\n"
        f"Qui je suis (pour le ton, ne pas recopier) : {(profile or 'développeur web indépendant')[:300]}"
    )
    text = client.chat(system, user, max_tokens=500, timeout=120) or ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip().strip('"').strip()
    if len(text) < 40:
        raise ValueError("Message vide retourné par l'agent local")
    sig = (signature or "").strip()
    return text + ("\n\n" + sig if sig else "")


def _ai_agency_message(client: Any, prospect: dict[str, Any], lang: str, signature: str, profile: str, locale: str = "") -> str:
    """Message à une agence web, rédigé par l'agent local à partir de ce que son site montre."""
    lang, locale = resolve_locale(lang, locale or prospect.get("locale") or "")
    info = (prospect.get("audit") or {}).get("agency") or {}
    tz_note = (
        "- Il est francophone, basé en Amérique du Sud (UTC-3, à 1 ou 2 heures d'écart avec le Québec).\n"
        if locale == "fr-CA"
        else "- Il est français, basé en Amérique du Sud (UTC-3).\n"
        if locale in ("pt-BR", "es-LATAM")
        else "- Il est français, basé en Amérique du Sud, et travaille aux heures de bureau européennes.\n"
    )
    system = (
        "Tu rédiges un premier e-mail d'un développeur web senior indépendant à une agence web qui ne l'attend pas. "
        "Il propose une collaboration de toute envergure en marque blanche ou en prestataire : "
        "projets complets de A à Z, missions longues ou à temps plein, lead dev, ou renfort ponctuel sur mesure. "
        "Le message doit être humain, court et honnête.\n"
        "Règles strictes :\n"
        "- 60 à 95 mots, sans titre, sans liste à puces, sans émoji.\n"
        "- Une seule phrase d'intro courte et neutre sur le point commun de stack/métier (sans compter leurs projets/employés, sans citer leurs clients, sans commenter leur organisation), puis qui il est et ce qu'il propose.\n"
        f"{tz_note}"
        "- N'invente ni client, ni chiffre, ni prix, ni délai.\n"
        "- Termine par UNE seule question simple.\n"
        "- N'ajoute pas de signature : elle sera ajoutée après.\n"
        "Retourne uniquement le texte du message."
    )
    user = (
        f"Langue du message : {LOCALE_PROMPT_NAMES.get(locale, LANG_NAMES[lang])}\n"
        f"Agence : {prospect.get('name')}\n"
        f"Ce que son site montre : {', '.join(info.get('specialties') or []) or 'rien de précis'}\n"
        f"Son propre site est fait avec : {info.get('own_cms') or 'inconnu'}\n"
        f"Titre de sa page d'accueil : {(prospect.get('audit') or {}).get('title') or 'inconnu'}\n\n"
        "Ce que je propose : renfort senior en marque blanche, WordPress et WooCommerce d'abord, mais aussi PHP, "
        "JavaScript, SEO technique, sécurité et performance ; thème ou extension sur mesure, site à réparer, à sécuriser ou à accélérer.\n"
        f"Qui je suis (pour le ton, ne pas recopier) : {(profile or 'développeur web senior indépendant')[:3000]}"
    )
    text = client.chat(system, user, max_tokens=500, timeout=120) or ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip().strip('"').strip()
    if len(text) < 40:
        raise ValueError("Message vide retourné par l'agent local")
    sig = (signature or "").strip()
    return text + ("\n\n" + sig if sig else "")
