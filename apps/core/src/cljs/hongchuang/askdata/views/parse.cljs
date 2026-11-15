(ns hongchuang.askdata.views.parse
  "多模态解析页 (指标 2): 粘贴文本/上传文件 → 格式识别 → 生成并展示解析代码与执行日志 → 写入数据源。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.parse :as p]
   [hongchuang.askdata.sources :as s]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- sync! [ev] (rf/dispatch-sync ev) (r/flush))

(defn- read-file! [file]
  (let [fr (js/FileReader.)]
    (set! (.-onload fr)
          (fn [_]
            (let [s (str (.-result fr))
                  i (.indexOf s ",")]
              (rf/dispatch [::p/file-read (.-name file) (subs s (inc i))]))))
    (set! (.-onerror fr) (fn [_] (rf/dispatch [::p/set-error "读取文件失败"])))
    (.readAsDataURL fr file)))

(defn- pick-file [file]
  (if (> (.-size file) (* 20 1024 1024))
    (sync! [::p/set-error "文件超过 20 MB"])
    (read-file! file))
  false)

(defn- step-title [n title extra]
  (ui/el [:span [:> ui/Tag {:color "blue"} n] " " title
          (when extra [:> ui/Text {:type "secondary"} (str "  " extra)])]))

(defn- source-card [{:keys [text file detecting?]}]
  [:> ui/Card {:title (step-title 1 "输入文本或文件"
                                 "支持 CSV / JSON / JSONL / YAML / XML / 日志 / Markdown / 键值对, 以及 PDF、Word、Excel 等文档")
               :class "parse-card"}
   [:> ui/TextArea {:rows 8 :value text :class "mono" :aria-label "待解析的文本"
                    :placeholder "粘贴要解析的文本, 例如试验报告、设备日志、接口返回的一段 JSON…"
                    :onChange #(sync! [::p/set-text (.. % -target -value)])}]
   [:div.parse-source-bar
    [:> ui/Space {:wrap true}
     [:> ui/Upload {:accept ".csv,.tsv,.json,.jsonl,.log,.txt,.md,.yaml,.yml,.xml,.kv,.pdf,.docx,.xlsx,.pptx"
                    :showUploadList false :beforeUpload pick-file}
      [:> ui/Button {:icon (ui/i :upload)} (if file "换个文件" "上传文件")]]
     (when file
       [:> ui/Space {:size 4}
        [:> ui/Tag {:icon (ui/i :file)} (:name file)]
        [:> ui/Button {:type "link" :size "small" :onClick #(sync! [::p/clear-file])} "清除"]])]
    [:> ui/Button {:type "primary" :icon (ui/i :search) :loading (boolean detecting?)
                   :disabled (and (str/blank? text) (nil? file))
                   :onClick #(rf/dispatch [::p/detect])}
     "识别格式"]]])

(defn- frame-table [{:keys [columns rows row_count truncated elapsed_ms]}]
  (when (seq columns)
    [:div.parse-frame
     [:> ui/Text {:type "secondary"}
      (str "预览 " (count rows) " 行 × " (count columns) " 列"
           (when (and row_count (> row_count (count rows))) (str " (共 " row_count " 行, 已截断)"))
           (when (some? elapsed_ms) (str " · " elapsed_ms " ms")))]
     [:> ui/Table
      {:rowKey "__i" :size "small" :scroll #js {:x "max-content"}
       :pagination {:pageSize 8 :showSizeChanger false :size "small" :hideOnSinglePage true}
       :dataSource (clj->js (map-indexed
                             (fn [i row]
                               (assoc (zipmap (map #(str "c" %) (range (count columns)))
                                              (map #(if (nil? %) "∅" (str %))
                                                   (take (count columns) (concat row (repeat nil)))))
                                      "__i" i))
                             rows))
       :columns (clj->js (map-indexed (fn [i c]
                                        {:title c :dataIndex (str "c" i) :key (str "c" i) :ellipsis true})
                                      columns))}]
     (when (or truncated (and row_count (> row_count (count rows))))
       [:> ui/Text {:type "warning"}
        "这里只展示预览行；写入时后端会用原始输入和已确认解析器重新全量解析，不会把预览当全量。"])]))

(defn- detect-card [{:keys [detect source parse file_name requires_llm]}]
  (when detect
    [:> ui/Card {:title (step-title 2 "识别结果" (when file_name (str "· " file_name)))
                 :class "parse-card"}
     [:> ui/Descriptions
      {:size "small" :column 4 :bordered true
       :items (clj->js
               [{:key "f" :label "格式" :children (p/format-label (:format detect))}
                {:key "c" :label "置信度" :children (str (js/Math.round (* 100 (:confidence detect))) "%")}
                {:key "e" :label "编码" :children (str/upper-case (:encoding detect))}
                {:key "n" :label "文本量"
                 :children (str (:chars source) " 字"
                                (when (:bytes source)
                                  (str " / " (.toFixed (/ (:bytes source) 1024) 1) " KB")))}])}]
     [:> ui/Paragraph {:type "secondary" :class "parse-evidence"} (:evidence detect)]
     (when requires_llm
       [:> ui/Alert {:type "warning" :showIcon true :class "parse-alert"
                     :title "内置规则拿不准这个格式"
                     :description "可以用下方“生成解析代码”: 大模型写出 def parse(text), 在沙箱里试跑通过后才返回。"}])
     [frame-table parse]]))

(defn- logs-view [logs elapsed_ms]
  (when (or (seq logs) (some? elapsed_ms))
    [:div.parse-logs-wrap
     [:> ui/Text {:type "secondary"} (str "沙箱执行" (when (some? elapsed_ms) (str " · " elapsed_ms " ms")))]
     (if (seq logs)
       [:pre.parse-logs (str/join "\n" logs)]
       [:> ui/Text {:type "secondary" :class "parse-evidence"} " 无输出 (print 内容会显示在这里)"])]))

(defn- code-card [{:keys [instruction codegen code generating? running? text file] :as p}]
  [:> ui/Card {:title (step-title 3 "解析代码" "大模型只生成代码, 执行在受限沙箱里完成")
               :class "parse-card"}
   [:div.parse-codegen-bar
    [:> ui/Input {:value instruction
                  :placeholder "可选: 说明字段含义或命名要求, 如“提取编号、最高温度、时长、结论”"
                  :onChange #(sync! [::p/set-instruction (.. % -target -value)])}]
    [:> ui/Button {:type "primary" :loading (boolean generating?)
                   :disabled (and (str/blank? text) (nil? file))
                   :onClick #(rf/dispatch [::p/codegen])}
     (if code "重新生成" "生成解析代码")]]
   (when codegen
     [:> ui/Space {:size 8 :wrap true :class "parse-codegen-meta"}
      [:> ui/Tag {:color "green"} (str "可执行 · 第 " (:attempts codegen 1) " 次尝试")]
      (when (:model codegen) [:> ui/Tag {} (:model codegen)])
      (when (:notes codegen) [:> ui/Text {:type "secondary"} (:notes codegen)])])
   (if (str/blank? code)
     [:> ui/Blank {:description "识别后如果内置规则不够, 点“生成解析代码”; 也可以手动粘贴代码"}]
     [:<>
      [:> ui/TextArea {:rows 16 :value code :class "mono parse-code" :aria-label "解析代码"
                       :onChange #(sync! [::p/set-code (.. % -target -value)])}]
      [:> ui/Button {:icon (ui/i :play) :loading (boolean running?) :onClick #(rf/dispatch [::p/run])}
       "用这段代码试跑"]])
   (when codegen
     [logs-view (get-in codegen [:preview :logs]) (get-in codegen [:preview :elapsed_ms])])
   (when-let [frame (or (:run p) (:preview codegen))]
     [frame-table frame])])

(defn- load-card [{:keys [load-result loading? exporting?] :as p} datasources manage?]
  (let [{:keys [datasource-id schema table create]} (:load p)
        frame @(rf/subscribe [::p/frame])
        options (for [d datasources
                      :when (= "active" (:status d))]
                  {:value (:id d) :label (str (:name d) " · " (s/type-label (:type d)))})
        n (count (:rows frame))]
    [:> ui/Card {:title (step-title 4 "写入数据源" (when (pos? n) (str "· 将写入 " n " 行")))
                 :class "parse-card"}
     (when (pos? n)
       [:div.parse-load-bar
        [:> ui/Text {:type "secondary"}
         (str "页面预览 " n " 行；导出和写入都会在后端重新全量解析原始输入。")]
        [:> ui/Space
         [:> ui/Button {:icon (ui/i :download) :loading (= "csv" exporting?)
                        :onClick #(rf/dispatch [::p/export "csv"])} "导出全量 CSV"]
         [:> ui/Button {:icon (ui/i :download) :loading (= "json" exporting?)
                        :onClick #(rf/dispatch [::p/export "json"])} "导出全量 JSON"]]])
     (when-not manage?
       [:> ui/Alert {:type "info" :showIcon true :class "parse-alert"
                     :title "写入数据源需要管理员权限"
                     :description "格式识别与生成代码不受影响; 请联系管理员执行写入, 或改用管理员账号登录。"}])
     (when manage?
      [:<>
     [:div.parse-fields
      [:div.parse-field
       [:> ui/Text {:type "secondary"} "数据源"]
       [:> ui/Select {:value datasource-id :options (clj->js options) :style {:width "100%"}
                      :placeholder "选择已启用的数据源"
                      :onChange #(sync! [::p/load-edit :datasource-id %])}]]
      [:div.parse-field
       [:> ui/Text {:type "secondary"} "Schema (可空)"]
       [:> ui/Input {:value schema :placeholder "public"
                     :onChange #(sync! [::p/load-edit :schema (.. % -target -value)])}]]
      [:div.parse-field
       [:> ui/Text {:type "secondary"} "目标表"]
       [:> ui/Input {:value table :placeholder "如 trial_report_parsed"
                     :onChange #(sync! [::p/load-edit :table (.. % -target -value)])}]]]
     [:div.parse-load-bar
      [:> ui/Space {:size 8}
       [:> ui/Switch {:checked (boolean create) :onChange #(sync! [::p/load-edit :create %])}]
       [:> ui/Text {:type "secondary"} "表不存在时按解析结果自动建表"]]
      [:> ui/Button {:type "primary" :icon (ui/i :save) :loading (boolean loading?)
                     :disabled (zero? n) :onClick #(rf/dispatch [::p/load])}
       "写入数据源"]]
     (when load-result
       [:> ui/Alert {:type "success" :showIcon true :class "parse-alert"
                     :title (str "已写入 " (:inserted load-result) " 行 → "
                                 (:schema load-result) "." (:table load-result))
                     :description (ui/el [:div
                                          [:div (str "表内现有 " (:total_rows load-result) " 行")]
                                          (when-let [g (:governance load-result)]
                                            [:div (if (:ok g)
                                                    (str "已自动刷新元数据并完成全量画像："
                                                         (get-in g [:profile :row_count] 0) " 行 / "
                                                         (get-in g [:profile :column_count] 0) " 列")
                                                    (:warning g))])
                                          [:pre.parse-sql (:sql load-result)]])}])])]))

(defn page []
  (let [{:keys [error] :as p} @(rf/subscribe [::p/state])
        datasources (:items @(rf/subscribe [::s/sources]))]
    [:div.page
     [:div.page-head
      [:h2.page-title "多模态解析"]
      [:> ui/Text {:type "secondary"} "文本与文档 → 结构化表, 代码可核对、可修改"]]
     (when error
       [:> ui/Alert {:type "error" :showIcon true :class "page-alert" :title error
                     :closable true :onClose #(rf/dispatch [::p/set-error nil])}])
     [source-card p]
     (when (:detect p) [detect-card (:detect p)])
     [code-card p]
     [load-card p datasources @(rf/subscribe [::subs/can? "datasource.manage"])]]))
