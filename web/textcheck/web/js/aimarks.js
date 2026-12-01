/* Признаки ИИ-текста: скрытые символы, подмена букв, шаблонные обороты, ритм.
   Всё работает в браузере. Возвращает те же «находки», что и LanguageTool:
   { offset, length, cat, title, message, replacements[] }. */
"use strict";

const AIMarks = (() => {
  // ---- Скрытые и «не те» символы ----
  const HIDDEN = {
    "​": ["Пробел нулевой ширины", ""],
    "‌": ["Разделитель нулевой ширины", ""],
    "‍": ["Соединитель нулевой ширины", ""],
    "⁠": ["Невидимый соединитель слов", ""],
    "﻿": ["Невидимый символ BOM", ""],
    "­": ["Мягкий перенос", ""],
    " ": ["Неразрывный пробел", " "],
    " ": ["Узкий неразрывный пробел", " "],
    " ": ["Тонкий пробел", " "],
    " ": ["Сверхтонкий пробел", " "],
    " ": ["Цифровой пробел", " "],
    " ": ["Пунктуационный пробел", " "],
    "　": ["Широкий пробел", " "],
    "᠎": ["Монгольский разделитель", ""],
  };
  const BIDI = /[‪-‮⁦-⁩‎‏]/;
  const VARIATION = /[︀-️]/;

  // Латинские буквы, которые выглядят как кириллические
  const LAT2CYR = {
    a: "а", e: "е", o: "о", p: "р", c: "с", x: "х", y: "у", k: "к", m: "м", t: "т", h: "н", b: "в",
    A: "А", B: "В", E: "Е", K: "К", M: "М", H: "Н", O: "О", P: "Р", C: "С", T: "Т", X: "Х", Y: "У",
  };

  // ---- Шаблонные обороты: [regex, вес для оценки, пояснение, чем заменить] ----
  // Замена — список вариантов или функция (найденный текст → варианты). "" — убрать оборот:
  // вместе с ним уходит хвост «, что» / «, et» и запятые, а следующее слово становится заглавным,
  // если оборот начинал предложение. Без замены (нет 4-го элемента) — только подсказка.
  const DEL = [""];
  const dropFirst = (m) => [m.replace(/^\S+\s+/u, "")];        // «ключевой фактор» → «фактор»
  const dropLast = (m) => [m.replace(/\s+\S+$/u, "")];          // «позволяет эффективно» → «позволяет»
  const pick = (map) => (m) => [map[m.toLowerCase().replace(/\s+/g, " ")] ?? ""];
  const RU = [
    ["(?:важно|стоит|следует|необходимо|хочется) (?:отметить|подчеркнуть|упомянуть)", 2, "Вводный штамп. Обычно можно просто удалить.", DEL],
    ["важно (?:понимать|помнить)", 1.5, "Вводный штамп.", DEL],
    ["в заключени[еи]|подводя итог\\p{L}*|в итоге можно сказать", 1.5, "Шаблонная концовка.", ["", "итак"]],
    ["в современном мире|в мире,? где|в (?:нашу|цифровую|современную) эпоху|в наше время|в сегодняшн\\p{L}+ (?:мире|реалиях)", 2, "Шаблонное вступление.", ["", "сейчас"]],
    ["давайте (?:разбер[её]мся|рассмотрим|погрузимся|вместе)|погрузимся|окун[её]мся", 2, "Обращение в стиле ИИ-ассистента.", DEL],
    ["игра\\p{L}+ (?:ключев|важн|решающ|значим)\\p{L}+ роль", 2, "Штамп «играет ключевую роль».", (m) => (/^играют/iu.test(m) ? ["важны"] : ["важен", "важна", "важно"])],
    ["ключев(?:ой|ые|ых|ым) (?:аспект|фактор|момент)\\p{L}*", 1.5, "Штамп.", dropFirst],
    ["не просто [\\p{L}-]+(?: [\\p{L}-]+)?,? (?:а|это)", 2, "Конструкция «не просто X, а Y» — частый приём ИИ. Перепишите своими словами."],
    ["широк\\p{L}+ (?:спектр|диапазон)\\p{L}*", 1.5, "Канцелярский штамп.", ["много", "разные"]],
    ["(?:комплексн|целостн|всесторонн)\\p{L}+ подход\\p{L}*", 1.5, "Канцелярский штамп.", dropFirst],
    ["неотъемлем\\p{L}+ част\\p{L}+", 1.5, "Штамп «неотъемлемая часть».", (m) => [m.replace(/^неотъемлем/iu, "важн"), m.replace(/^\S+\s+/u, "")]],
    ["(?:уникальн|незаменим|революционн|инновационн|бесшовн|беспрецедентн)\\p{L}*", 1, "Рекламное превосходство без фактов.", DEL],
    ["откройте для себя|раскр\\p{L}+ (?:свой |весь )?потенциал|на новый уровень", 2, "Рекламный штамп.", (m) => (/^откройте/iu.test(m) ? ["узнайте", "попробуйте"] : DEL)],
    ["надеюсь,? (?:это|эта информация) (?:поможет|была полезн\\p{L}+)|отличный вопрос", 3, "Фраза из ответа чат-бота.", DEL],
    ["как (?:языковая модель|ИИ|искусственный интеллект),? я|я не могу (?:предоставить|выполнить)", 4, "Прямой след чат-бота.", DEL],
    ["безусловно|несомненно|конечно же", 1, "Усилитель, который ничего не добавляет.", DEL],
    ["более того|кроме того|помимо этого|вместе с тем", 0.5, "Связка, которую ИИ ставит слишком часто.", ["", "ещё", "также"]],
    ["(?:значительно|существенно) (?:улучш|повыш|увелич|упрощ)\\p{L}+", 1, "Обещание без цифр.", dropFirst],
    ["позволяет (?:эффективно|легко|быстро|значительно)", 1, "Штамп «позволяет эффективно».", dropLast],
    ["вот (?:несколько|основные|ключевые) [\\p{L}]+", 1.5, "Типичное начало списка у ИИ.", (m) => [m.replace(/^вот\s+/iu, "")]],
  ];
  const EN = [
    ["delv(?:e|es|ing)", 3, "“Delve” is a well-known LLM tell.", pick({ delve: "look", delves: "looks", delving: "looking" })],
    ["it'?s (?:important|worth|crucial) (?:to note|noting|to remember)", 2, "Filler opener.", DEL],
    ["in today'?s (?:world|fast-paced|digital|ever-changing)\\p{L}*", 2, "Template opener.", ["", "today"]],
    ["tapestry|testament to|realm of|landscape of", 2, "Overused LLM metaphor.", pick({ tapestry: "mix", "testament to": "proof of" })],
    ["seamless(?:ly)?|leverag(?:e|ing)|unlock(?:ing)? the|elevate|embark|foster(?:ing)?|showcas(?:e|ing)", 1, "Buzzword.",
      pick({ seamless: "smooth", seamlessly: "smoothly", leverage: "use", leveraging: "using", "unlock the": "open the",
             "unlocking the": "opening the", elevate: "improve", embark: "start", foster: "support", fostering: "supporting",
             showcase: "show", showcasing: "showing" })],
    ["navigat(?:e|ing) the (?:complexities|world|landscape)", 2, "Template phrase.", (m) => [/^navigating/iu.test(m) ? "dealing with it" : "deal with it"]],
    ["i hope this helps|great question|as an ai(?: language model)?", 3, "Chatbot phrase.", DEL],
    ["in conclusion|in summary|to sum up", 1.5, "Template conclusion.", ["", "so"]],
    ["moreover|furthermore|additionally", 0.7, "Connector LLMs overuse.", ["", "also"]],
    ["robust|crucial|pivotal|vibrant|meticulous(?:ly)?|intricate|cutting[- ]edge|game[- ]changer", 1, "Inflated adjective.",
      pick({ robust: "solid", crucial: "important", pivotal: "important", vibrant: "lively", meticulous: "careful",
             meticulously: "carefully", intricate: "complex", "cutting-edge": "modern", "cutting edge": "modern",
             "game-changer": "big change", "game changer": "big change" })],
    ["not (?:just|only|merely) [\\p{L}-]+(?: [\\p{L}-]+)?,? but", 1.5, "“Not just X, but Y” construction. Rewrite in your own words."],
  ];
  const ET = [
    ["(?:on|tasub) (?:oluline |)(?:märkida|rõhutada|meeles pidada)|oluline on (?:märkida|rõhutada|meeles pidada|mõista)", 2, "Вводный штамп («важно отметить»). Обычно можно просто удалить.", DEL],
    ["tänapäeva (?:kiiresti muutuvas |digitaalses |kaasaegses |)(?:maailmas|ühiskonnas)|tänapäeva digiajastul", 2, "Шаблонное вступление («в современном мире»).", ["", "praegu", "tänapäeval"]],
    ["kokkuvõtteks|kokkuvõttes võib (?:öelda|järeldada)|lõpetuseks", 1.5, "Шаблонная концовка («в заключение»).", ["", "seega"]],
    ["(?:süveneme|sukeldume|vaatame lähemalt|uurime lähemalt)", 2, "Обращение в стиле ИИ-ассистента («давайте разберёмся»).", ["", "vaatame"]],
    ["mängi\\p{L}* (?:olulist|keskset|võtme|otsustavat|olulist)\\p{L}* rolli|võtmerolli", 2, "Штамп «играет важную роль».", (m) => (/^mängivad/iu.test(m) ? ["on olulised"] : ["on oluline"])],
    ["(?:olulis|peamis)\\p{L}* (?:aspekt|tegur)\\p{L}*|võtmetegur\\p{L}*", 1.5, "Штамп.", (m) => [/^võtme/iu.test(m) ? m.slice(5) : m.replace(/^\S+\s+/u, "")]],
    ["(?:ei ole|pole) (?:pelgalt|lihtsalt|ainult) [\\p{L}-]+(?: [\\p{L}-]+)?,? vaid", 2, "Конструкция «не просто X, а Y» — частый приём ИИ. Перепишите своими словами."],
    ["(?:lai|laia|laias) (?:valik|valikut|spekter|spektrit|spektris)", 1.5, "Канцелярский штамп («широкий спектр»).", ["palju", "erinevaid"]],
    ["terviklik\\p{L}* lähenemis\\p{L}*|lahutamatu\\p{L}* osa\\p{L}*", 1.5, "Штамп.", dropFirst],
    ["(?:ainulaadne|ainulaadse|uuenduslik|revolutsiooniline|sujuv|sujuvalt|enneolematu)\\p{L}*", 1, "Рекламное превосходство без фактов.", DEL],
    ["avasta(?:ge)? enda jaoks|(?:ava|avage|vallanda) (?:oma |kogu )?potentsiaal\\p{L}*|uuele tasemele", 2, "Рекламный штамп.", (m) => (/^avasta/iu.test(m) ? ["proovi", "tutvu"] : DEL)],
    ["loodan,? et (?:see|sellest) (?:aitab|oli abi|on abiks)|suurepärane küsimus", 3, "Фраза из ответа чат-бота.", DEL],
    ["(?:tehisintellekti|keelemudeli)na,? (?:ma|ei)|ma ei saa (?:pakkuda|täita)", 4, "Прямой след чат-бота.", DEL],
    ["kahtlemata|vaieldamatult", 1, "Усилитель, который ничего не добавляет.", DEL],
    ["lisaks sellele|veelgi enam|pealegi", 0.5, "Связка, которую ИИ ставит слишком часто.", ["", "ka"]],
    ["siin on (?:mõned|peamised|olulisemad|mõningad) \\p{L}+", 1.5, "Типичное начало списка у ИИ.", (m) => [m.replace(/^siin on\s+/iu, "")]],
  ];
  const compile = (list) => list.map(([src, w, hint, fix]) =>
    [new RegExp(`(?<![\\p{L}\\p{N}])(?:${src})(?![\\p{L}\\p{N}])`, "giu"), w, hint, fix]);

  /** Варианты замены для найденного оборота: регистр как в тексте; для «убрать» — какой кусок
   *  убрать (с хвостом «, что» и запятыми) и надо ли сделать следующую букву заглавной. */
  function fixFor(text, m, fix) {
    let offset = m.index, length = m[0].length;
    if (!fix) return { offset, length, replacements: [] };
    const atStart = /(?:^|[.!?…]\s+|\n\s*)$/u.test(text.slice(0, offset));
    const capital = /^\p{Lu}/u.test(m[0]) || atStart;
    const variants = (typeof fix === "function" ? fix(m[0]) : fix)
      .map((v) => (capital && v ? v[0].toUpperCase() + v.slice(1) : v));
    let capNext = false;
    if (variants.includes("")) {
      const after = text.slice(offset + length);
      if (atStart) {
        // «Важно отметить, что технологии…» → «Технологии…»
        length += after.match(/^(?:,?\s+(?:что|чтобы|et|that)(?=\s))?[,:]?[.!?…]*\s*/u)[0].length;
        capNext = true;
        if (offset + length >= text.length) {   // убрали последнее предложение — и пробел перед ним
          const before = text.slice(0, offset).match(/\s*$/u)[0].length;
          offset -= before; length += before; capNext = false;
        }
      } else if (/,\s$/u.test(text.slice(0, offset)) && after.startsWith(",")) {
        // «Это, безусловно, важно» → «Это важно»
        const before = text.slice(0, offset).match(/,\s$/u)[0].length;
        offset -= before; length += before + 1;
      } else if (/^[.!?…;:]/u.test(after)) {
        // «Это, безусловно.» → «Это.»
        const before = text.slice(0, offset).match(/,?\s*$/u)[0].length;
        offset -= before; length += before;
      } else {
        length += after.match(/^(?:,?\s+(?:что|чтобы|et|that)(?=\s))?,?[ \t]*/u)[0].length;
      }
    }
    return { offset, length, replacements: [...new Set(variants)], capNext };
  }
  const RU_RX = compile(RU);
  const EN_RX = compile(EN);
  const ET_RX = compile(ET);
  const MARKDOWN = /\*\*[^*\n]+\*\*|^#{1,6} +|^\s*[-*] \*\*/gmu;

  function sentences(text) {
    return text.split(/(?<=[.!?…])\s+|\n{2,}/u).map((s) => s.trim()).filter((s) => /\p{L}/u.test(s));
  }

  function wordsOf(text) {
    return text.match(/[\p{L}\p{N}][\p{L}\p{N}'’-]*/gu) || [];
  }

  function scan(text) {
    const found = [];
    const reasons = [];
    let score = 0;

    // 1. Скрытые символы
    let hiddenCount = 0;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      let info = HIDDEN[ch];
      if (!info && BIDI.test(ch)) info = ["Управляющий символ направления текста", ""];
      if (!info && VARIATION.test(ch) && !/\p{Extended_Pictographic}/u.test(text.slice(Math.max(0, i - 2), i))) info = ["Селектор варианта", ""];
      if (!info) {
        const cp = text.codePointAt(i);
        if (cp >= 0xE0000 && cp <= 0xE007F) {
          info = ["Невидимый тег-символ (так прячут водяные знаки)", ""];
          found.push({ offset: i, length: 2, cat: "hidden", title: info[0], message: "Символ не виден, но остаётся в тексте при копировании.", replacements: [info[1]], hiddenChar: true });
          hiddenCount++; i++; continue;
        }
      }
      if (info) {
        found.push({ offset: i, length: 1, cat: "hidden", title: info[0],
          message: info[1] === " " ? "Выглядит как обычный пробел, но это другой символ." : "Символ не виден, но остаётся в тексте при копировании.",
          replacements: [info[1]], hiddenChar: true });
        if (ch !== " ") hiddenCount++;
      }
    }
    if (hiddenCount) {
      score += Math.min(35, 12 + hiddenCount * 3);
      reasons.push(`Скрытых символов: ${hiddenCount}. Так иногда помечают сгенерированный текст.`);
    }

    // 2. Слова со смесью кириллицы и латиницы
    let mixed = 0;
    for (const m of text.matchAll(/[\p{L}]+/gu)) {
      const w = m[0];
      if (/\p{Script=Cyrillic}/u.test(w) && /\p{Script=Latin}/u.test(w)) {
        const fixed = [...w].map((c) => LAT2CYR[c] || c).join("");
        if (!/\p{Script=Latin}/u.test(fixed)) {
          mixed++;
          found.push({ offset: m.index, length: w.length, cat: "hidden", title: "Латинские буквы в русском слове",
            message: "Слово выглядит нормально, но часть букв латинская. Поиск и проверка его не найдут.", replacements: [fixed] });
        }
      }
    }
    if (mixed) reasons.push(`Слов с подменёнными буквами: ${mixed}.`);

    // 3. Шаблонные обороты
    const cyr = (text.match(/\p{Script=Cyrillic}/gu) || []).length;
    const lat = (text.match(/\p{Script=Latin}/gu) || []).length;
    const sets = cyr >= lat ? [RU_RX, EN_RX, ET_RX] : [EN_RX, ET_RX, RU_RX];
    let phraseWeight = 0, phraseCount = 0;
    for (const set of sets) {
      for (const [rx, w, hint, fix] of set) {
        rx.lastIndex = 0;
        for (const m of text.matchAll(rx)) {
          if (found.some((f) => f.cat === "ai" && m.index < f.offset + f.length && f.offset < m.index + m[0].length)) continue;
          found.push({ ...fixFor(text, m, fix), cat: "ai", title: "Похоже на ИИ", message: hint, weight: w });
          phraseWeight += w; phraseCount++;
        }
      }
    }

    // 4. Остатки Markdown
    let md = 0;
    for (const m of text.matchAll(MARKDOWN)) {
      md++;
      const clean = m[0].replace(/\*\*/g, "").replace(/^#{1,6} +/, "");
      found.push({ offset: m.index, length: m[0].length, cat: "ai", title: "Разметка Markdown",
        message: "Звёздочки и решётки остаются, когда текст скопирован из чат-бота.", replacements: [clean], weight: 2 });
    }
    if (md) { score += Math.min(15, md * 4); reasons.push(`Остатки разметки Markdown: ${md}.`); }

    // 5. Ритм и типографика
    const words = wordsOf(text);
    const per100 = words.length ? 100 / Math.max(words.length, 60) : 0;
    if (phraseCount) {
      score += Math.min(45, phraseWeight * per100 * 9);
      reasons.push(`Шаблонных оборотов: ${phraseCount}.`);
    }

    const sents = sentences(text);
    if (sents.length >= 5) {
      const lens = sents.map((s) => wordsOf(s).length);
      const mean = lens.reduce((a, b) => a + b, 0) / lens.length;
      const sd = Math.sqrt(lens.reduce((a, b) => a + (b - mean) ** 2, 0) / lens.length);
      const cv = sd / (mean || 1);
      if (cv < 0.3 && mean > 9) {
        score += 15;
        reasons.push("Предложения почти одинаковой длины. У людей ритм обычно рванее.");
      } else if (cv < 0.42 && mean > 9) {
        score += 7;
        reasons.push("Ритм предложений довольно ровный.");
      }
    }

    const dashes = (text.match(/ — /g) || []).length;
    if (sents.length && dashes / sents.length > (cyr >= lat ? 0.6 : 0.25) && dashes >= 4) {
      score += 8;
      reasons.push(`Много длинных тире: ${dashes} на ${sents.length} предложений.`);
    }

    const triads = (text.match(/[\p{L}-]+, [\p{L}-]+ (?:и|ja|and) [\p{L}-]+/gu) || []).length;
    if (sents.length >= 4 && triads / sents.length > 0.35) {
      score += 6;
      reasons.push(`Частые перечисления из трёх: ${triads}.`);
    }

    const bullets = (text.match(/^\s*(?:[-•*]|\d+[.)]) /gmu) || []).length;
    const lines = text.split("\n").filter((l) => l.trim()).length;
    if (lines >= 6 && bullets / lines > 0.5) {
      score += 6;
      reasons.push("Текст в основном из списков.");
    }

    if (words.length < 40 && score > 0) reasons.push("Текст короткий, оценка неточная.");
    score = Math.round(Math.min(100, score));
    return { found, score, reasons };
  }

  return { scan };
})();
