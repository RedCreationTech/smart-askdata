(ns hongchuang.askdata.views.ddl
  "智能建表页 (06 §4, 指标 3): 自然语言描述或数据样本 → 逻辑结构 (IR) → 目标库 DDL
   → 预检 (dry-run) → 确认执行 → 回读校验。目标方言由所选数据源的类型决定。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.ddl :as d]
   [hongchuang.askdata.sources :as s]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]))

(defn- sync! [ev] (rf/dispatch-sync ev))

(defn- copy! [text]
  (try
    (-> (.. js/navigator -clipboard (writeText text))
        (.then (fn [_] (ui/toast! "已复制到剪贴板")))
        (.catch (fn [_] (ui/toast! :error "复制失败, 请手动选择文本"))))
    (catch :default _
      (ui/toast! :error "当前环境不支持剪贴板, 请手动复制"))))

(defn- step-title [n title extra]
  (ui/el [:span [:> ui/Tag {:color "blue"} n] " " title
          (when extra [:> ui/Text {:type "secondary"} (str "  " extra)])]))

(defn- type-label [t] (get s/type-label t t))

;; ---------------------------------------------------------------- 输入
(defn- ds-option [{:keys [id name type status]}]
  {:value id
   :label (str name " · " (type-label type) (when (not= "active" status) " (未启用)"))
   :disabled (not= "active" status)})

(defn- choose-file! [event]
  (let [input (.-target event)
        file (aget (.-files input) 0)]
    (when file
      (let [token (random-uuid)
            finish (fn [text error]
                     (sync! [::d/file-read token (.-name file) text error]))]
        (sync! [::d/choose-file token])
        (set! (.-value input) "")
        (if (> (.-size file) 1048576)
          (finish nil "请选择 1 MiB 以内的 UTF-8 样本文件")
          (-> (.arrayBuffer file)
              (.then (fn [buffer]
                       (finish (.decode (js/TextDecoder. "utf-8" #js {:fatal true}) buffer) nil)))
              (.catch (fn [_] (finish nil "无法读取样本，请使用 UTF-8 编码")))))))))

(defn- input-card
  [{:keys [mode ds-id intent sample table schema_name] :as p} datasources]
  [:> ui/Card {:title (step-title 1 "目标与输入" "方言由数据源类型决定: PostgreSQL / MySQL / 达梦 / 金仓 / Neo4j")}
   [:> ui/Form {:layout "vertical"}
    [:> ui/FormItem {:label "目标数据源"
                     :extra "已保存的数据源: 口令由 Core 解密, 不会出现在页面或接口响应里"}
     [:> ui/Select {:value ds-id :style {:width "100%"} :showSearch true :optionFilterProp "label"
                    :placeholder (if (seq datasources) "选择要建表的数据源" "还没有可用的数据源")
                    :notFoundContent (ui/el [:> ui/Text {:type "secondary"} "先到「数据源」页登记一个"])
                    :options (clj->js (mapv ds-option datasources))
                    :onChange #(sync! [::d/set-ds %])}]]
    [:> ui/FormItem {:label "输入方式"}
     [:> ui/Segmented {:value (name mode)
                       :options (clj->js [{:label "自然语言描述" :value "intent"}
                                          {:label "数据样本" :value "sample"}])
                       :onChange #(sync! [::d/set-mode (keyword %)])}]]
    (if (= :intent mode)
      [:> ui/FormItem {:label "建表需求"
                       :extra "例如: 一张批次放行记录表, 记录批次号、产品名称、生产日期、收率, 收率保留 4 位小数"}
       [:> ui/TextArea {:rows 4 :value intent :aria-label "建表需求"
                        :placeholder "用业务语言描述这张表: 存什么、有哪些字段、怎么唯一标识一条记录"
                        :onChange #(sync! [::d/set-input :intent (.. % -target -value)])}]]
      [:> ui/FormItem {:label "数据样本"
                       :extra "可选 UTF-8 文件（上限 1 MiB），也可直接粘贴或修改。样本用于推断结构，建表后为空表。"}
       [:div
        [:input {:type "file" :accept ".csv,.tsv,.json" :aria-label "选择样本文件" :onChange choose-file!}]
        (when-let [f (:sample-file p)]
          [:p {:role "status"} (str (:name f) " · " (:rows f) " 行样本 · " (:columns f) " 列")])
        [:> ui/TextArea {:rows 6 :value sample :class "mono" :aria-label "数据样本"
                        :placeholder "batch_no,inspected_on,fee\n0007,2026-12-01,12.3500"
                        :onChange #(sync! [::d/set-input :sample (.. % -target -value)])}]]])
    [:div.ddl-inputs
     [:> ui/FormItem {:label "表名" :extra "英文 snake_case；样本模式留空时使用 t_sample"}
      [:> ui/Input {:value table :placeholder "batch_release"
                    :onChange #(sync! [::d/set-input :table (.. % -target -value)])}]]
     [:> ui/FormItem {:label "Schema" :extra "可留空, Neo4j 忽略"}
      [:> ui/Input {:value schema_name :placeholder "public"
                    :onChange #(sync! [::d/set-input :schema_name (.. % -target -value)])}]]]
    [:div.ddl-run-bar
     [:> ui/Button {:type "primary" :icon (ui/i :build) :loading (boolean (:drafting? p))
                    :disabled (or (nil? ds-id)
                                  (and (= :intent mode) (str/blank? intent))
                                  (and (= :sample mode) (str/blank? sample)))
                    :onClick #(rf/dispatch [::d/draft])}
      "生成建表语句"]]]])

;; ---------------------------------------------------------------- 草案
(defn- col-type [{:keys [type length precision scale]}]
  (cond
    (and length (contains? #{"varchar" "char"} type)) (str type "(" length ")")
    precision (str type "(" precision (when scale (str "," scale)) ")")
    :else type))

(defn- ir-table [ir]
  (let [rows (map-indexed (fn [i c] (assoc c :key i)) (:columns ir))
        m (fn [row] (js->clj row :keywordize-keys true))
        cols [{:title "列名" :dataIndex "name" :key "name" :width 160}
              {:title "类型" :key "type" :width 150
               :render (fn [_ row] (col-type (m row)))}
              {:title "可空" :key "nullable" :width 70
               :render (fn [_ row] (if (:nullable (m row)) "是" "否"))}
              {:title "主键" :key "pk" :width 70
               :render (fn [_ row] (when (:pk (m row)) "✓"))}
              {:title "唯一" :key "unique" :width 70
               :render (fn [_ row] (when (:unique (m row)) "✓"))}
              {:title "自增" :key "autoincrement" :width 70
               :render (fn [_ row] (when (:autoincrement (m row)) "✓"))}
              {:title "注释" :dataIndex "comment" :key "comment"}]]
    [:> ui/Table {:size "small" :rowKey "key" :pagination false :scroll #js {:x "max-content"}
                  :dataSource (clj->js rows) :columns (clj->js cols)}]))

(defn- draft-card [draft]
  (let [ir (:ir draft)
        meta (:meta draft)
        target (get d/target-label (:target draft) (:target draft))
        stmts (:ddl draft)]
    [:> ui/Card {:title (step-title 2 "逻辑结构与目标库语句"
                                     (str "目标方言 " target " · "
                                          (if (= "sample" (:source meta))
                                            "按样本推断"
                                            (str "大模型生成" (when-let [m (:model meta)] (str " (" m ")"))))))
                 :extra (ui/el [:> ui/Space {:size 8}
                         (when (:attempts meta)
                           [:> ui/Tag {:color "geekblue"} (str "第 " (:attempts meta) " 次通过")])
                         [:> ui/Button {:size "small" :icon (ui/i :copy)
                                        :onClick #(copy! (str/join ";\n\n" stmts))} "复制 DDL"]])}
     [:div.ddl-meta
      [:span "表: " [:b (:table ir)]]
      (when (:schema ir) [:span (str "Schema: ") [:b (:schema ir)]])
      (when (:comment ir) [:span (str "说明: ") [:b (:comment ir)]])]
     [ir-table ir]
     (when (seq (:indexes ir))
       (into [:div.ddl-meta [:span "索引: "]]
             (for [[i idx] (map-indexed vector (:indexes ir))]
               ^{:key i}
               [:> ui/Tag {:color (if (:unique idx) "gold" "default")}
                (str (str/join " + " (:columns idx)) (when (:unique idx) " · 唯一"))])))
     (when (seq (:relationships ir))
       (into [:div.ddl-meta [:span "图关系模型: "]]
             (for [[i rel] (map-indexed vector (:relationships ir))]
               ^{:key i}
               [:> ui/Tag {:color "purple"}
                (str (:from_label rel) " -[" (:type rel) "]→ " (:to_label rel)
                     (when (seq (:properties rel))
                       (str " · 属性 " (str/join ", " (:properties rel)))))])))
     [:div.ddl-statements
      (for [[i s] (map-indexed vector stmts)]
        ^{:key i} [:pre.ddl-sql-item s])]]))

;; ---------------------------------------------------------------- 预检 / 执行
(defn- stmt-kinds [stmts]
  (frequencies (map (fn [s]
                      (cond
                        (str/starts-with? s "CREATE TABLE") "CREATE TABLE"
                        (str/starts-with? s "CREATE UNIQUE INDEX") "CREATE INDEX"
                        (str/starts-with? s "CREATE INDEX") "CREATE INDEX"
                        (str/starts-with? s "CREATE CONSTRAINT") "CREATE CONSTRAINT"
                        (str/starts-with? s "COMMENT ON") "COMMENT ON"
                        :else "其他"))
                    stmts)))

(defn- readback-view [{:keys [table schema columns extra_columns constraints found objects reason] :as rb}]
  (let [yn (fn [v] (case v true "是" false "否" "未取得"))]
    (if (contains? rb :constraints)
      [:div
       [:div.ddl-meta [:span "约束与索引"]
        (for [c constraints]
          ^{:key c} [:> ui/Tag {:color (if (some #{c} found) "green" "red")} c])]
       (when (seq objects)
         [:div.ddl-readback [:table
          [:caption "图库实际定义"]
          [:thead [:tr [:th "库内名称"] [:th "类型"] [:th "作用对象"] [:th "属性"]]]
          [:tbody (for [{:keys [name kind entity labels properties]} objects]
                    ^{:key [name kind]} [:tr [:th {:scope "row"} name] [:td kind]
                                         [:td (str (if (= entity "NODE") "节点 " "关系 ") (str/join ", " labels))]
                                         [:td (str/join ", " properties)]])]]])]
      [:div
       [:div.ddl-meta
        (when table [:span "回读表 " [:b (str/join "." (remove str/blank? [schema table]))]])
        (when (seq columns) [:b (str (count (filter :ok columns)) "/" (count columns) " 个字段匹配")])
        (when reason [:span.ddl-warn (get {"catalog_unavailable" "语句已提交，未取得数据库目录，请先核对目标库"
                                     "ambiguous_table" "同名表无法唯一定位"
                                     "table_not_found" "数据库目录中未找到目标表"} reason reason)])
        (when (seq extra_columns) [:span.ddl-warn (str "多余字段 " (str/join ", " extra_columns))])]
       (when (seq columns)
         [:div.ddl-readback [:table
          [:caption "实际库结构与建模草案逐列核对"]
          [:thead [:tr (for [h ["字段" "预期类型" "库内类型" "主键（预期 / 实际）" "可空（预期 / 实际）" "核验结果"]]
                         ^{:key h} [:th {:scope "col"} h])]]
          [:tbody (for [c columns]
                    ^{:key (:name c)}
                    [:tr [:th {:scope "row"} (:name c)] [:td (:expected c)] [:td (or (:actual c) "未取得")]
                     [:td (str (yn (:expected_pk c)) " / " (yn (:actual_pk c)))]
                     [:td (str (yn (:expected_nullable c)) " / " (yn (:actual_nullable c)))]
                     [:td (if (:ok c) "一致" "有差异")]])]]])])))

(defn- run-card [{:keys [preview previewing? result applying? error] :as p} can-apply? ds]
  (let [stmts (:statements preview)
        ir (get-in p [:draft :ir])
        tname (or (:table ir) "未命名表")
        rb-ok (get-in result [:readback :ok])]
    [:> ui/Card {:title (step-title 3 "预检与执行" "先 dry-run 看语句, 确认后才真正落库")}
     [:> ui/Alert {:type "info" :showIcon true :class "page-alert"
                   :title "建表预检 · 表、索引、注释及图约束"
                   :description "单语句、无 DROP/ALTER/TRUNCATE/DELETE; 表名列名做合法性校验; 只读账号会被目标库拒绝并原样回显报错。"}]
     [:div.ddl-run-bar
      [:> ui/Button {:icon (ui/i :eye) :loading (boolean previewing?)
                     :disabled (or (nil? ir) applying? (some? result)) :onClick #(rf/dispatch [::d/preview])} "预检 (dry-run)"]
      [:> ui/Popconfirm {:title (str "在 " (or (:name ds) "所选数据源") " 上真实执行?")
                         :description (str "将执行 " (count stmts) " 条语句，目标为 " tname "，请核对目标对象。")
                         :okText "执行" :cancelText "再想想"
                         :disabled (or (nil? preview) (not can-apply?) (some? result))
                         :onConfirm #(rf/dispatch [::d/apply])}
       [:> ui/Button {:type "primary" :danger true :icon (ui/i :play)
                      :loading (boolean applying?)
                      :disabled (or (nil? preview) (not can-apply?) (some? result))}
        "确认执行"]]
      (when-not can-apply?
        [:> ui/Text {:type "secondary"} "执行建表需要「数据源管理」权限"])]
     (when preview
       [:div.ddl-preview
        (into [:> ui/Space {:size 8 :wrap true}
               [:> ui/Tag {:color "blue"} (str "目标 " (get d/target-label (:target preview) (:target preview)))]
               [:> ui/Tag {:color "green"} (if result "已执行" "未执行")]]
              (for [[k v] (stmt-kinds stmts)]
                ^{:key k} [:> ui/Tag (str k " × " v)]))
        [:pre.ddl-sql (str/join ";\n\n" stmts)]])
     (when error
       [:> ui/TransientAlert {:type "error" :showIcon true :class "page-alert" :title error :closable false}])
     (when result
       [:> ui/Alert {:type (if rb-ok "success" "warning") :showIcon true :class "page-alert"
                     :title (str "已执行 " (:executed result) " 条语句 · "
                                 (if rb-ok "回读校验通过" "回读校验未通过"))
                     :description (ui/el
                                   [:div
                                    [:div (str "耗时 " (:exec_ms result) " ms")]
                                    [readback-view (:readback result)]
                                    (when-let [g (:governance result)]
                                      [:div {:style {:marginTop 8}}
                                       (if (:ok g)
                                         [:> ui/Tag {:color "green"}
                                          (str "已自动重扫并生成全量画像 · "
                                               (get-in g [:profile :row_count] 0) " 行 · "
                                               (get-in g [:profile :column_count] 0) " 列")]
                                         [:> ui/Tag {:color "orange"} (:warning g)])])
                                    (when-not rb-ok
                                      [:div.ddl-warn "请按目标库中的实际结构核对本次执行结果。"])])}])]))

;; ---------------------------------------------------------------- 页面
(defn page []
  (let [{:keys [error] :as p} @(rf/subscribe [::d/state])
        p (or p d/blank)
        datasources (or (:items @(rf/subscribe [::s/sources])) [])
        can-apply? @(rf/subscribe [::subs/can? "datasource.manage"])
        ds (first (filter #(= (:ds-id p) (:id %)) datasources))]
    [:div.page
     [:div.page-head
      [:h2.page-title "智能建表"]
      [:> ui/Text {:type "secondary"} "自然语言或数据样本 → 目标库 DDL, 预检通过后一键建表并回读校验"]]
     (when error
       [:> ui/TransientAlert {:type "error" :showIcon true :class "page-alert" :title error
                     :closable true :onClose #(sync! [::d/set-input :error nil])}])
     (if (empty? datasources)
       [:> ui/Card
        [:> ui/Blank {:description "还没有数据源, 智能建表需要先选目标库"}
         [:> ui/Button {:type "primary"
                        :onClick #(rf/dispatch [:hongchuang.askdata.events/navigate :sources {}])}
          "去登记数据源"]]]
       [:div {:inert (boolean (:applying? p))} [input-card p datasources]])
     (when-let [draft (:draft p)]
       [:<> ^{:key "draft"} [draft-card draft]
           ^{:key "run"} [run-card p can-apply? ds]])]))
