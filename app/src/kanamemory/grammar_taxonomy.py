"""Grammar-system taxonomy tree for the study path's 语法 view (pure).

Reorganizes grammar lessons (study_lines.GRAMMAR: grammar items outside the
word-line domains pronunciation/expression) into a 3-level grammatical taxonomy:
    grammar_category (depth 0) -> grammar_section (depth 1) -> entry (depth 2)

Each section title explicitly names the concrete Japanese grammatical forms it
contains. Empty categories/sections in a subset or personal route are omitted,
and any grammar lesson not listed in the static taxonomy (e.g. personal or
third-party library additions) is grouped under a trailing fallback category so
no grammar item is ever hidden.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping

from .study_lines import GRAMMAR, entry_line

GRAMMAR_CATEGORY_KIND = "grammar_category"
GRAMMAR_SECTION_KIND = "grammar_section"
CUSTOM_GRAMMAR_CATEGORY_ID = "custom_grammar"
CUSTOM_GRAMMAR_CATEGORY_TITLE = "扩展与补充语法"

_FALLBACK_CHUNK_SIZE = 5

GRAMMAR_TAXONOMY: tuple[tuple[str, str, tuple[tuple[str, str, tuple[str, ...]], ...]], ...] = (
    (
        "predication_reference",
        "判断句・存在・指代与修饰",
        (
            (
                "copula_and_ka",
                "判断与疑问：です・ではありません・でした・だ・か",
                (
                    "grammar:copula:polite",
                    "grammar:copula:negative",
                    "grammar:copula:past",
                    "grammar:plain:copula",
                    "grammar:question:ka",
                ),
            ),
            (
                "demonstratives",
                "指示词：これ／それ／あれ・この・ここ",
                (
                    "grammar:demonstrative:pronouns",
                    "grammar:demonstrative:determiners",
                    "grammar:demonstrative:places",
                ),
            ),
            (
                "existence_location",
                "存在与方位：ある／いる・に・上／下／中",
                (
                    "grammar:existence:aru_iru",
                    "grammar:particle_ni:existence",
                    "grammar:location:relative",
                ),
            ),
            (
                "relative_clauses",
                "连体修饰：动词句＋名词・が／の・という",
                (
                    "grammar:relative:verb_noun",
                    "grammar:usage:relative_ga_no",
                    "grammar:usage:relative_content",
                    "grammar:usage:relative_external",
                ),
            ),
            (
                "nominalization_cleft",
                "名词化与强调句：こと／の・〜のは…だ",
                (
                    "grammar:nominalization:koto_no",
                    "grammar:usage:focus_no_wa",
                ),
            ),
        ),
    ),
    (
        "case_particles_quantity",
        "格助词・并列与数量范围",
        (
            (
                "topic_and_subject",
                "话题与主语：は（话题／对比）・が（主语／焦点／好恶）",
                (
                    "grammar:topic:wa",
                    "grammar:usage:contrast_wa",
                    "grammar:particle_ga:subject",
                    "grammar:usage:focus_ga",
                    "grammar:preference:ga",
                ),
            ),
            (
                "no_and_o",
                "领属与宾语：の・を",
                (
                    "grammar:particle_no:possession",
                    "grammar:particle_o:object",
                ),
            ),
            (
                "ni_and_e",
                "时间・方向与对象：に（时间／接受者）・に／へ",
                (
                    "grammar:particle_ni:time",
                    "grammar:particle_ni:destination",
                    "grammar:particle_ni:recipient",
                ),
            ),
            (
                "de_to_kara_made",
                "场所・手段・同伴与起止：で・と・から・まで",
                (
                    "grammar:particle_de:location",
                    "grammar:particle_de:means",
                    "grammar:particle_to:companionship",
                    "grammar:particle_kara_made:range",
                ),
            ),
            (
                "additive_listing",
                "追加与并列列举：も・と／や・とか",
                (
                    "grammar:particle_mo:additive",
                    "grammar:listing:to_ya",
                    "grammar:listing:toka",
                ),
            ),
            (
                "counters_duration_approx",
                "数量・约数与均分：助数词・时长・くらい／ごろ・ずつ・数量＋も",
                (
                    "grammar:quantity:counters",
                    "grammar:quantity:duration_frequency",
                    "grammar:quantity:kurai_goro",
                    "grammar:quantity:zutsu",
                    "grammar:usage:quantity_mo",
                ),
            ),
            (
                "interrogative_quantifiers",
                "疑问词全称肯定否定：誰も〜ない・誰でも",
                (
                    "grammar:usage:interrogative_negative",
                    "grammar:usage:interrogative_any",
                ),
            ),
        ),
    ),
    (
        "focus_restriction_degree",
        "副助词・限定・强调与程度",
        (
            (
                "basic_restriction",
                "范围限定：だけ・しか〜ない・ばかり・にすぎない",
                (
                    "grammar:focus:dake",
                    "grammar:focus:shika",
                    "grammar:focus:bakari",
                    "grammar:limit:ni_suginai",
                ),
            ),
            (
                "extreme_focus",
                "极端与焦点强调：さえ・こそ・からこそ・にほかならない",
                (
                    "grammar:focus:sae",
                    "grammar:focus:koso",
                    "grammar:reason:karakoso",
                    "grammar:assertion:ni_hokanaranai",
                ),
            ),
            (
                "additive_escalation",
                "递进累加：だけでなく・はもちろん・のみならず・上に・に加えて",
                (
                    "grammar:focus:dake_denaku",
                    "grammar:exam:wa_mochiron",
                    "grammar:exam:nominarazu",
                    "grammar:exam:ue_ni",
                    "grammar:exam:ni_kuwaete",
                ),
            ),
            (
                "scope_kagiri_kakete",
                "界限与特例：に限り・限りでは・に限らず・に限って・にかけては",
                (
                    "grammar:restriction:ni_kagiri",
                    "grammar:exam:kagiri",
                    "grammar:restriction:ni_kagirazu",
                    "grammar:exception:ni_kagitte",
                    "grammar:usage:kagitte_trust",
                    "grammar:exam:ni_kakete",
                ),
            ),
            (
                "degree_discrepancy",
                "程度与预期反差：ほど・どころか・わりに・にしては",
                (
                    "grammar:exam:degree_hodo",
                    "grammar:exam:dokoroka",
                    "grammar:exam:wari_ni",
                    "grammar:exam:ni_shitewa",
                ),
            ),
            (
                "partial_negation",
                "部分否定：とは限らない・必ずしも〜ない・ないことはない",
                (
                    "grammar:exam:towa_kagiranai",
                    "grammar:exam:kanarazushimo",
                    "grammar:exam:nai_kotowanai",
                ),
            ),
        ),
    ),
    (
        "verb_inflection",
        "动词活用体系",
        (
            (
                "verb_groups_polite",
                "三类动词与礼貌体：词典形・ます・ません・ました",
                (
                    "grammar:verb:groups",
                    "grammar:verb:masu",
                    "grammar:verb:masen",
                    "grammar:verb:polite_past",
                ),
            ),
            (
                "plain_negative_past",
                "普通体否定与过去：ない形・た形・なかった",
                (
                    "grammar:verb:nai_godan",
                    "grammar:verb:nai_ichidan_irregular",
                    "grammar:verb:ta",
                    "grammar:verb:nakatta",
                ),
            ),
            (
                "te_form_part1",
                "て形（一）：一段／不规则・う／つ／る→って・行って",
                (
                    "grammar:te_form:ichidan_irregular",
                    "grammar:te_form:godan_uru_tsu",
                    "grammar:te_form:iku_exception",
                ),
            ),
            (
                "te_form_part2",
                "て形（二）：む／ぶ／ぬ→んで・く／ぐ／す→いて／いで／して",
                (
                    "grammar:te_form:godan_mu",
                    "grammar:te_form:godan_bu_nu",
                    "grammar:te_form:godan_ku_gu_su",
                ),
            ),
            (
                "volitional_imperative",
                "意志・命令与禁止：意志形（〜よう）・命令形・辞书形＋な",
                (
                    "grammar:volitional:form",
                    "grammar:command:imperative",
                    "grammar:prohibition:dictionary_na",
                ),
            ),
        ),
    ),
    (
        "adjectives_comparison_derivation",
        "形容词活用・比较与性质派生",
        (
            (
                "adj_inflection",
                "い／な形容词活用：くない・かった・な形容词否定与过去",
                (
                    "grammar:adjective:i",
                    "grammar:adjective:na",
                    "grammar:adjective:i_negative",
                    "grammar:adjective:i_past",
                    "grammar:adjective:na_negative_past",
                ),
            ),
            (
                "adj_adverbial_nominal",
                "副词化・连接与名词化：く／に・くて／で・〜さ・〜み",
                (
                    "grammar:adjective:adverbial",
                    "grammar:adjective:connection",
                    "grammar:nominalization:sa",
                    "grammar:nominalization:mi",
                ),
            ),
            (
                "comparison_system",
                "比较表达：より・ほうが・いちばん・ほど〜ない",
                (
                    "grammar:comparison:yori",
                    "grammar:comparison:hou",
                    "grammar:comparison:ichiban",
                    "grammar:comparison:hodo_negative",
                ),
            ),
            (
                "degree_ease_suffixes",
                "过度与难易派生：〜すぎる・〜やすい／〜にくい",
                (
                    "grammar:degree:sugiru",
                    "grammar:ease:yasui_nikui",
                ),
            ),
            (
                "tendency_suffixes",
                "性质倾向接尾辞：〜がち・〜気味・〜っぽい・〜だらけ",
                (
                    "grammar:usage:suffix_gachi",
                    "grammar:usage:suffix_gimi",
                    "grammar:usage:suffix_ppoi",
                    "grammar:usage:suffix_darake",
                ),
            ),
        ),
    ),
    (
        "aspect_change_compounds",
        "动作时体・状态变化与复合动词",
        (
            (
                "progressive_result_state",
                "持续与结果状态：〜ている・〜てある・まま・つつある",
                (
                    "grammar:te_iru:progressive",
                    "grammar:te_iru:result",
                    "grammar:aspect:habit_iru",
                    "grammar:aspect:te_aru",
                    "grammar:state:mama",
                    "grammar:progress:tsutsu_aru",
                ),
            ),
            (
                "subsidiary_te_verbs",
                "补助动词时体：ておく・てみる・てしまう・ていく・てくる",
                (
                    "grammar:aspect:te_oku",
                    "grammar:aspect:te_miru",
                    "grammar:aspect:te_shimau_completion",
                    "grammar:aspect:te_shimau_regret",
                    "grammar:aspect:te_iku",
                    "grammar:aspect:te_kuru",
                ),
            ),
            (
                "state_habit_change",
                "状态与习惯变化：くなる／くする・ようになる／する・ようになっている",
                (
                    "grammar:change:naru",
                    "grammar:change:suru",
                    "grammar:aspect:you_ni_naru",
                    "grammar:habit:you_ni_suru",
                    "grammar:usage:mechanism_you",
                ),
            ),
            (
                "temporal_point_attempt",
                "时点・险些与尝试：ところ・ところだった・たばかり・ようとする",
                (
                    "grammar:phase:tokoro",
                    "grammar:near_miss:tokorodatta",
                    "grammar:phase:ta_bakari",
                    "grammar:attempt:you_to_suru",
                ),
            ),
            (
                "experience_occasional",
                "经历与偶发：たことがある・ことがある・ないことがある",
                (
                    "grammar:experience:ta_koto",
                    "grammar:frequency:koto_ga_aru",
                    "grammar:usage:occasional_koto",
                ),
            ),
            (
                "phase_compounds",
                "阶段复合动词：〜始める／終わる・〜続ける・〜出す・〜かける",
                (
                    "grammar:phase:hajimeru_owaru",
                    "grammar:phase:tsuzukeru",
                    "grammar:usage:compound_dasu",
                    "grammar:usage:compound_kakeru",
                ),
            ),
            (
                "completion_manner_compounds",
                "完成与方式复合动词：〜切る・〜抜く・〜込む・〜直す・〜損なう・〜合う",
                (
                    "grammar:usage:compound_kiru",
                    "grammar:usage:compound_nuku",
                    "grammar:usage:compound_komu",
                    "grammar:usage:compound_naosu",
                    "grammar:usage:compound_sokonau",
                    "grammar:usage:compound_au",
                ),
            ),
        ),
    ),
    (
        "requests_modality_intentions",
        "请求・许可・义务・建议与愿望",
        (
            (
                "requests_invitations",
                "请求与劝诱：てください・ないでください・てもらえませんか・ませんか・ましょう",
                (
                    "grammar:request:te_kudasai",
                    "grammar:request:naide",
                    "grammar:usage:request_benefactive",
                    "grammar:invitation:masenka",
                    "grammar:invitation:mashou",
                ),
            ),
            (
                "permission_obligation",
                "许可・禁止与义务：てもいい・てはいけない・なければならない・なくてもいい",
                (
                    "grammar:permission:te_mo_ii",
                    "grammar:prohibition:te_wa",
                    "grammar:obligation:nakereba",
                    "grammar:permission:nakutemo",
                ),
            ),
            (
                "desires",
                "愿望表达：たい・たがる・ほしい・てほしい",
                (
                    "grammar:desire:tai",
                    "grammar:desire:tagaru",
                    "grammar:desire:hoshii",
                    "grammar:desire:te_hoshii",
                ),
            ),
            (
                "intentions_decisions_rules",
                "打算与决定规章：ようと思う・つもり・ことにする／なる／している／なっている",
                (
                    "grammar:intention:you_to_omou",
                    "grammar:intention:tsumori",
                    "grammar:decision:koto_ni_suru",
                    "grammar:decision:koto_ni_naru",
                    "grammar:usage:personal_rule",
                    "grammar:rule:koto_ni_natteiru",
                ),
            ),
            (
                "advice_norms",
                "建议与应当：たほうがいい・べきだ・ことだ・に限る・に越したことはない",
                (
                    "grammar:advice:hou_ga_ii",
                    "grammar:norm:beki",
                    "grammar:exam:koto_advice",
                    "grammar:exam:advice_ni_kagiru",
                    "grammar:exam:ni_koshita",
                ),
            ),
            (
                "constraints_compulsion",
                "情理制约与不得不：わけにはいかない・ことはない・ざるを得ない・ずにはいられない・からには",
                (
                    "grammar:constraint:wakeniwa",
                    "grammar:necessity:kotowanai",
                    "grammar:necessity:zaruwoenai",
                    "grammar:compulsion:zuniwa_irarenai",
                    "grammar:commitment:karaniwa",
                ),
            ),
        ),
    ),
    (
        "voice_giving_receiving",
        "自他・可能・授受与受身使役",
        (
            (
                "transitivity_perception",
                "自他对应与感官可能：自动词／他动词・見える／聞こえる",
                (
                    "grammar:transitivity:pairs",
                    "grammar:usage:perception",
                ),
            ),
            (
                "potential_ability",
                "可能与能力：可能形・ことができる・られる可能义",
                (
                    "grammar:ability:potential",
                    "grammar:ability:koto_ga_dekiru",
                    "grammar:usage:rareru_potential",
                ),
            ),
            (
                "giving_benefactive",
                "物品与行为授受：あげる・くれる・もらう・てあげる／てくれる／てもらう",
                (
                    "grammar:giving:ageru",
                    "grammar:giving:kureru",
                    "grammar:giving:morau",
                    "grammar:benefactive:te_ageru",
                    "grammar:benefactive:te_kureru",
                    "grammar:benefactive:te_morau",
                ),
            ),
            (
                "passive_spontaneous",
                "受身与自发：れる／られる（直接受身／受害受身／自然产生）",
                (
                    "grammar:passive:form",
                    "grammar:passive:direct",
                    "grammar:passive:adversity",
                    "grammar:usage:rareru_spontaneous",
                ),
            ),
            (
                "causative_forced",
                "使役与使役受身：せる／させる・させられる",
                (
                    "grammar:causative:form",
                    "grammar:causative:permission",
                    "grammar:causative_passive:forced",
                ),
            ),
        ),
    ),
    (
        "time_purpose_quotation",
        "时间先后・目的・引用与疑问从句",
        (
            (
                "sequence_without",
                "先后与否定伴随：て形连接・てから・前に・後で・ないで・ずに",
                (
                    "grammar:sequence:te",
                    "grammar:sequence:te_kara",
                    "grammar:sequence:mae",
                    "grammar:sequence:ato",
                    "grammar:sequence:naide",
                    "grammar:negative:zu_ni",
                ),
            ),
            (
                "simultaneous_listing",
                "时点・同时与举例：とき・ながら・つつ・たり〜たりする",
                (
                    "grammar:time:toki",
                    "grammar:parallel:nagara",
                    "grammar:parallel:tsutsu",
                    "grammar:listing:tari",
                ),
            ),
            (
                "spans_intervals_repetition",
                "期间・时机与重复：間／間に・うちに・最中に・たびに",
                (
                    "grammar:time:aida_aidani",
                    "grammar:time:uchi_ni",
                    "grammar:exam:saichuu",
                    "grammar:time:tabi_ni",
                ),
            ),
            (
                "immediate_prerequisite_steps",
                "紧接与前置步骤：たとたん・次第・て以来・て初めて・た上で・てからでないと",
                (
                    "grammar:exam:ta_totan",
                    "grammar:exam:shidai_immediate",
                    "grammar:exam:te_irai",
                    "grammar:exam:te_hajimete",
                    "grammar:time:uede",
                    "grammar:exam:te_kara_denaito",
                ),
            ),
            (
                "culmination_ageku_sue",
                "周折后的结果：あげく・末に",
                (
                    "grammar:exam:ageku",
                    "grammar:exam:sue_ni",
                ),
            ),
            (
                "purpose_forms",
                "目的与目标：〜に行く・ために・ように・べく",
                (
                    "grammar:purpose:ni_iku",
                    "grammar:purpose:tame",
                    "grammar:purpose:you_ni",
                    "grammar:purpose:beku",
                ),
            ),
            (
                "quotation_embedded_q",
                "引用・转述与嵌入疑问：と・ように言う・疑问句＋か・かどうか",
                (
                    "grammar:quotation:to",
                    "grammar:usage:you_ni_iu",
                    "grammar:embedded_question:ka",
                    "grammar:embedded_question:ka_douka",
                ),
            ),
        ),
    ),
    (
        "cause_condition_concession",
        "原因・假定条件与转折让步",
        (
            (
                "reasons_basic",
                "原因与归因（一）：から・ので・し・て／で・おかげ／せい",
                (
                    "grammar:reason:kara",
                    "grammar:reason:node",
                    "grammar:reason:shi",
                    "grammar:reason:te",
                    "grammar:cause:okage_sei",
                ),
            ),
            (
                "reasons_advanced",
                "原因与缘由（二）：ものだから・ばかりに・あまり・ことから・だけに・だけあって",
                (
                    "grammar:exam:mono_dakara",
                    "grammar:exam:bakari_ni",
                    "grammar:exam:amari",
                    "grammar:exam:koto_kara",
                    "grammar:exam:dake_ni",
                    "grammar:exam:dake_atte",
                ),
            ),
            (
                "conditionals_four",
                "假定条件四形：と・ば・たら・なら（含契机发现与后项限制）",
                (
                    "grammar:conditional:to",
                    "grammar:conditional:ba",
                    "grammar:conditional:tara",
                    "grammar:conditional:nara",
                    "grammar:usage:conditional_discovery",
                    "grammar:usage:conditional_volition",
                ),
            ),
            (
                "proportional_counterfactual",
                "比例与反事实假定：ば〜ほど・反事实たら／ば・としたら・ものなら",
                (
                    "grammar:exam:ba_hodo",
                    "grammar:conditional:counterfactual_tara",
                    "grammar:conditional:counterfactual_ba",
                    "grammar:exam:to_shitara",
                    "grammar:exam:mono_nara",
                ),
            ),
            (
                "necessary_sufficient_cond",
                "充分与必要条件：さえ〜ば・ない限り・ないことには",
                (
                    "grammar:exam:sae_ba",
                    "grammar:exam:nai_kagiri",
                    "grammar:exam:nai_kotoniwa",
                ),
            ),
            (
                "contrast_concession_basic",
                "转折与让步（一）：けど／が・のに・ても",
                (
                    "grammar:contrast:kedo",
                    "grammar:contrast:noni",
                    "grammar:concession:temo",
                ),
            ),
            (
                "concession_formal_1",
                "书面让步（二）：にもかかわらず・ものの・つつ（も）・とはいえ",
                (
                    "grammar:concession:nimo_kakawarazu",
                    "grammar:concession:monono",
                    "grammar:concession:tsutsu",
                    "grammar:concession:towaie",
                ),
            ),
            (
                "concession_formal_2",
                "让步与徒劳（三）：にしても・からといって・たところで",
                (
                    "grammar:exam:ni_shitemo",
                    "grammar:exam:kara_toitte",
                    "grammar:exam:ta_tokorode",
                ),
            ),
        ),
    ),
    (
        "epistemic_evidential_exclamatory",
        "推量・样态传闻・结论与感叹",
        (
            (
                "epistemic_possibility",
                "推量与可能性：だろう／でしょう・かもしれない・に違いない・得る／得ない",
                (
                    "grammar:inference:darou",
                    "grammar:inference:kamoshirenai",
                    "grammar:inference:nichigainai",
                    "grammar:possibility:eru_enai",
                ),
            ),
            (
                "evidential_appearance_hearsay",
                "样态・传闻与依据判断：そうだ・ようだ・みたいだ・らしい",
                (
                    "grammar:evidence:sou_appearance",
                    "grammar:evidence:sou_hearsay",
                    "grammar:evidence:you",
                    "grammar:evidence:mitai",
                    "grammar:evidence:rashii",
                    "grammar:likeness:rashii",
                ),
            ),
            (
                "explanation_hazu_wake",
                "说明与逻辑结论：のだ／んです・はずだ／はずがない・わけだ／わけではない／わけがない",
                (
                    "grammar:explanation:n_da",
                    "grammar:expectation:hazu",
                    "grammar:expectation:hazu_negative",
                    "grammar:explanation:wake",
                    "grammar:explanation:wakedehanai",
                    "grammar:explanation:wakeganai",
                ),
            ),
            (
                "rephrase_risk_difficulty",
                "转述结论・风险与难办：ということだ・かねる・かねない・おそれがある・どころではない",
                (
                    "grammar:exam:toiu_kotoda_hearsay",
                    "grammar:exam:toiu_kotoda_conclusion",
                    "grammar:difficulty:kaneru",
                    "grammar:risk:kanenai",
                    "grammar:risk:osore",
                    "grammar:exam:dokorodewa",
                ),
            ),
            (
                "mono_koto_exclamation",
                "常理・追忆与感叹反问：ものだ・たものだ・ものではない・ものか・ことか",
                (
                    "grammar:generalization:mono",
                    "grammar:exam:mono_emotion",
                    "grammar:recollection:mono",
                    "grammar:norm:monodewanai",
                    "grammar:exam:mono_ka",
                    "grammar:exam:koto_emotion",
                ),
            ),
        ),
    ),
    (
        "spoken_particles_contractions",
        "口语终助词・会话缩约与语气",
        (
            (
                "final_particles_soft",
                "基础与柔和终助词：ね・よ・句末の・な／かな・わ／さ",
                (
                    "grammar:conversation:ne",
                    "grammar:conversation:yo",
                    "grammar:conversation:sentence_final_no",
                    "grammar:conversation:particle_na_kana",
                    "grammar:conversation:particle_wa_sa",
                ),
            ),
            (
                "final_particles_confirm_emph",
                "确认・反诘与强势终助词：っけ・じゃないか・じゃん・もん／もの・ぞ／ぜ",
                (
                    "grammar:conversation:particle_kke",
                    "grammar:conversation:janaika",
                    "grammar:conversation:particle_jan",
                    "grammar:conversation:particle_mon",
                    "grammar:conversation:particle_zo_ze",
                ),
            ),
            (
                "casual_topic_evaluation",
                "口语提顿引用与评价：って・なんて／なんか",
                (
                    "grammar:conversation:tte",
                    "grammar:conversation:nante_nanka",
                ),
            ),
            (
                "colloquial_contractions",
                "口语缩约与连音：てる・ちゃう・とく・なきゃ・てくれ・ねえ／すげえ",
                (
                    "grammar:conversation:teru",
                    "grammar:conversation:chau",
                    "grammar:conversation:toku",
                    "grammar:conversation:nakya",
                    "grammar:conversation:te_kure_rough",
                ),
            ),
        ),
    ),
    (
        "keigo_and_register",
        "敬语体系与语体风格",
        (
            (
                "respectful_sonkeigo",
                "尊敬语：专用尊敬动词・お〜になる・れる／られる・てくださる",
                (
                    "grammar:respect:special",
                    "grammar:respect:o_ni_naru",
                    "grammar:usage:rareru_respect",
                    "grammar:respect:te_kudasaru",
                ),
            ),
            (
                "humble_kenjougo",
                "谦让语与委婉请求：お／ご〜する・伺う等・ていただく・させていただく・ていただけますか",
                (
                    "grammar:humble:o_suru",
                    "grammar:humble:special",
                    "grammar:humble:te_itadaku",
                    "grammar:usage:sasete_itadaku",
                    "grammar:request:te_itadakemasuka",
                ),
            ),
            (
                "teichou_and_written_style",
                "郑重语・书面体与禁令：申す／参る／おる・だ／である体・べからず",
                (
                    "grammar:politeness:teichou",
                    "grammar:style:desu_dearu",
                    "grammar:prohibition:bekarazu",
                ),
            ),
        ),
    ),
    (
        "formal_compound_postpositions",
        "书面复合辞（话题・依据・伴随・对比）",
        (
            (
                "topic_target_role",
                "话题・对象与立场身份：について・に関して・をめぐって・に対して・にとって・として・に代わって",
                (
                    "grammar:topic:ni_tsuite",
                    "grammar:topic:ni_kanshite",
                    "grammar:exam:wo_megutte",
                    "grammar:target:ni_taishite",
                    "grammar:viewpoint:ni_totte",
                    "grammar:role:toshite",
                    "grammar:exam:ni_kawari",
                ),
            ),
            (
                "setting_occasion_prior",
                "场域・时机与先行：において・際に・に際して・にあたって・に先立って",
                (
                    "grammar:setting:ni_oite",
                    "grammar:exam:sai",
                    "grammar:exam:ni_saishite",
                    "grammar:exam:ni_atatte",
                    "grammar:exam:ni_sakidatte",
                ),
            ),
            (
                "source_cause_means",
                "来源・根据与媒介：によると・によって・を通して／を通じて",
                (
                    "grammar:source:ni_yoruto",
                    "grammar:cause:ni_yotte",
                    "grammar:variation:ni_yotte",
                    "grammar:means:wo_tooshite",
                ),
            ),
            (
                "basis_compliance_adaptation",
                "依据・遵循与调整：とおり・に基づいて・をもとに・に沿って・に従って・に応じて",
                (
                    "grammar:basis:toori",
                    "grammar:basis:ni_motozuite",
                    "grammar:exam:wo_motoni",
                    "grammar:exam:ni_sotte",
                    "grammar:usage:shitagatte_rules",
                    "grammar:exam:ni_oujite",
                ),
            ),
            (
                "accompanying_change",
                "伴随与联动变化：につれて・に伴って・に従って",
                (
                    "grammar:change:ni_tsurete",
                    "grammar:change:ni_tomonatte",
                    "grammar:change:ni_shitagatte",
                ),
            ),
            (
                "representation_regardless",
                "代表列举与不论条件：をはじめ・にかかわらず・を問わず",
                (
                    "grammar:exam:wo_hajime",
                    "grammar:independence:ni_kakawarazu",
                    "grammar:exam:wo_towazu",
                ),
            ),
            (
                "contrast_rephrasing",
                "对比与修正说法：のに対して・にひきかえ・反面・一方で・というより",
                (
                    "grammar:contrast:no_ni_taishite",
                    "grammar:exam:ni_hikikae",
                    "grammar:exam:hanmen",
                    "grammar:exam:ippou_de",
                    "grammar:exam:toiu_yori",
                ),
            ),
        ),
    ),
    (
        "zh_ja_contrast_orthography",
        "中日对比・汉字词义・标点与称呼",
        (
            (
                "syntax_punctuation_kinship",
                "中日语序・标点与家人称呼：谓语殿后・、・。「」〜・内外亲属称呼",
                (
                    "grammar:zh_ja:left_branching_order",
                    "grammar:zh_ja:punctuation_and_orthography",
                    "grammar:zh_ja:kinship_address_and_uchi_soto",
                ),
            ),
            (
                "kanji_shapes_and_friends",
                "中日汉字与同形词辨异：新字体简繁・半假朋友・假朋友・国字借字",
                (
                    "grammar:zh_ja:shinjitai_shapes",
                    "grammar:zh_ja:partial_cognates",
                    "grammar:zh_ja:false_friends_basic",
                    "grammar:zh_ja:kokuji_and_ateji",
                ),
            ),
        ),
    ),
)


def _is_grammar_entry(entry: Mapping) -> bool:
    return entry_line(entry) == GRAMMAR


def _summarize_entries(entries: list[Mapping]) -> dict[str, int]:
    total = len(entries)
    added = sum(entry.get("state", "new") != "new" for entry in entries)
    started = sum(entry.get("state") == "started" for entry in entries)
    completed = sum(entry.get("state") == "completed" for entry in entries)
    return {
        "total": total,
        "added": added,
        "started": started,
        "completed": completed,
        "new": total - added,
    }


def _short_grammar_label(entry: Mapping) -> str:
    raw = str(entry.get("title") or entry.get("id") or "").strip()
    head = raw.split("：")[0].strip()
    return head or raw


def _make_section(
    sec_id: str,
    sec_title: str,
    cat_id: str,
    cat_title: str,
    entries: list[Mapping],
) -> dict:
    progress = _summarize_entries(entries)
    return {
        "id": sec_id,
        "title": sec_title,
        "category_id": cat_id,
        "category_title": cat_title,
        "entries": entries,
        "progress": progress,
        "new_count": progress["new"],
    }


def _make_category(cat_id: str, cat_title: str, sections: list[dict]) -> dict:
    cat_entries = [entry for section in sections for entry in section["entries"]]
    progress = _summarize_entries(cat_entries)
    return {
        "id": cat_id,
        "title": cat_title,
        "sections": sections,
        "progress": progress,
        "new_count": progress["new"],
    }


def build_grammar_taxonomy_tree(overview: Mapping) -> list[dict]:
    """Build a 3-level grammatical taxonomy tree from ``overview``'s grammar entries."""
    ordered_entries: list[Mapping] = []
    seen_entry_ids: set[str] = set()
    by_lookup: dict[str, list[Mapping]] = {}

    for stage in overview.get("stages", ()):
        for unit in stage.get("units", ()):
            for section in unit.get("sections", ()):
                for entry in section.get("entries", ()):
                    if not _is_grammar_entry(entry):
                        continue
                    eid = str(entry["id"])
                    if eid in seen_entry_ids:
                        continue
                    seen_entry_ids.add(eid)
                    ordered_entries.append(entry)
                    cid = str(entry.get("content_id") or eid)
                    by_lookup.setdefault(cid, []).append(entry)
                    if eid != cid:
                        by_lookup.setdefault(eid, []).append(entry)

    if not ordered_entries:
        return []

    placed: set[str] = set()
    categories: list[dict] = []

    for cat_id, cat_title, sec_specs in GRAMMAR_TAXONOMY:
        built_sections: list[dict] = []
        for sec_id, sec_title, target_ids in sec_specs:
            sec_entries: list[Mapping] = []
            for target_id in target_ids:
                for entry in by_lookup.get(target_id, ()):
                    eid = str(entry["id"])
                    if eid not in placed:
                        placed.add(eid)
                        sec_entries.append(entry)
            if sec_entries:
                built_sections.append(_make_section(sec_id, sec_title, cat_id, cat_title, sec_entries))
        if built_sections:
            categories.append(_make_category(cat_id, cat_title, built_sections))

    extras = [entry for entry in ordered_entries if str(entry["id"]) not in placed]
    if extras:
        grouped: dict[str, list[Mapping]] = {}
        for entry in extras:
            group = str(entry.get("category") or entry.get("teaching_group") or "").strip()
            grouped.setdefault(group, []).append(entry)
        custom_sections: list[dict] = []
        sec_idx = 0
        for group_name, group_entries in grouped.items():
            for offset in range(0, len(group_entries), _FALLBACK_CHUNK_SIZE):
                chunk = group_entries[offset : offset + _FALLBACK_CHUNK_SIZE]
                labels = list(dict.fromkeys(label for e in chunk if (label := _short_grammar_label(e))))
                joined = "・".join(labels) if labels else f"补充语法 {sec_idx + 1}"
                if group_name and group_name not in joined and len(labels) > 1:
                    sec_title = f"{group_name}：{joined}"
                else:
                    sec_title = joined
                custom_sections.append(
                    _make_section(
                        f"{CUSTOM_GRAMMAR_CATEGORY_ID}_{sec_idx}",
                        sec_title,
                        CUSTOM_GRAMMAR_CATEGORY_ID,
                        CUSTOM_GRAMMAR_CATEGORY_TITLE,
                        chunk,
                    )
                )
                sec_idx += 1
        categories.append(
            _make_category(CUSTOM_GRAMMAR_CATEGORY_ID, CUSTOM_GRAMMAR_CATEGORY_TITLE, custom_sections)
        )

    return categories


def grammar_taxonomy_nodes(categories: list[dict], *, expanded=None) -> Iterator[tuple[tuple[str, str], Mapping, int]]:
    """Yield taxonomy rows in display order, optionally pruning collapsed branches."""
    for category in categories:
        category_key = (GRAMMAR_CATEGORY_KIND, category["id"])
        yield category_key, category, 0
        if expanded is not None and category_key not in expanded:
            continue
        for section in category["sections"]:
            section_key = (GRAMMAR_SECTION_KIND, section["id"])
            yield section_key, section, 1
            if expanded is not None and section_key not in expanded:
                continue
            for entry in section["entries"]:
                yield ("entry", entry["id"]), entry, 2
