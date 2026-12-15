(ns hongchuang.askdata.views.sources
  "数据源 (06 §3.7): 列表 → 新建向导 (连接信息 / 测试连接 / 保存并扫描) → 详情 (表结构、样例数据) → 选表生成语义草稿。
  连接与扫描由 AI Plane 执行; 密码只在提交时发送一次, 之后界面上只显示“已设置”。"
  (:require
   [clojure.string :as str]
   [goog.object :as gobj]
   [hongchuang.askdata.events :as ev]
   [hongchuang.askdata.format :as fmt]
   [hongchuang.askdata.labels :as l]
   [hongchuang.askdata.router :as router]
   [hongchuang.askdata.sources :as s]
   [hongchuang.askdata.subs :as subs]
   [hongchuang.askdata.ui :as ui]
   [re-frame.core :as rf]
   [reagent.core :as r]))

(defn- sync! [ev] (rf/dispatch-sync ev) (r/flush))

(def status-badge
  {"active" ["success" "可用"] "error" ["error" "连接失败"] "draft" ["default" "未测试"] "disabled" ["default" "已停用"]})

(defn- status [{st :status}]
  (let [[b t] (status-badge st ["default" st])] [:> ui/Badge {:status b :text t}]))

(defn- readonly-tag [{:keys [readonly_verified status type]}]
  (cond
    (and (= type "neo4j") (= status "active")) [:> ui/Tag {} "只读权限未核验"]
    readonly_verified [:> ui/Tag {:color "green"} "只读账号"]
    (= "active" status) [:> ui/Tooltip {:title "账号有写权限。问数始终以只读事务执行, 仍建议换成只读账号"}
                         [:> ui/Tag {:color "orange"} "非只读账号"]]
    :else nil))

(defn- address [{:keys [conn type]}]
  (if (= "sqlite" type)
    (:database conn)
    (str (:host conn) ":" (:port conn) (when-let [db (:database conn)] (str " / " db)))))

(defn- kind-tag [t] [:> ui/Tag {} (s/type-label t t)])

;; ---------------------------------------------------------------- 新建 / 编辑
(defn- field [{:keys [label id err extra]} control]
  [:> ui/FormItem {:label label :htmlFor id :validateStatus (when err "error") :help err :extra extra} control])

(defn- conn-form [{:keys [form touched? edit-id]}]
  (let [errs (when touched? (s/form-errors form (some? edit-id)))
        t (:type form)
        sqlite? (= "sqlite" t)
        on #(fn [e] (sync! [::s/wizard-edit % (.. e -target -value)]))]
    [:> ui/Form {:layout "vertical" :requiredMark false :class "ds-form"}
     [field {:label "类型" :id "ds-type"}
      [:> ui/RadioGroup {:id "ds-type" :value (:type form) :disabled (some? edit-id) :optionType "button"
                         :onChange #(sync! [::s/wizard-edit :type (.. % -target -value)])
                         :options (clj->js (for [[v l] s/types] {:value v :label l}))}]]
     [:> ui/Row {:gutter 16}
      [:> ui/Col {:span 12}
       [field {:label "名称" :id "ds-name" :err (:name errs)}
        [:> ui/Input {:id "ds-name" :placeholder "如: ERP 生产库 (只读)" :value (:name form) :onChange (on :name)}]]]
      [:> ui/Col {:span 12}
       [field {:label "编码" :id "ds-code" :err (:code errs)
               :extra (when-not (:code errs) "语义模型用编码引用数据源, 保存后不可修改")}
        [:> ui/Input {:id "ds-code" :class "mono" :placeholder "erp" :value (:code form) :disabled (some? edit-id)
                      :onChange (on :code)}]]]]
     (when (s/needs? t :host)
       [:> ui/Row {:gutter 16}
        [:> ui/Col {:span 16}
         [field {:label "主机" :id "ds-host" :err (:host errs)}
          [:> ui/Input {:id "ds-host" :placeholder "10.0.0.12 或 db.example.com" :value (:host form) :onChange (on :host)}]]]
        [:> ui/Col {:span 8}
         [field {:label "端口" :id "ds-port" :err (:port errs)}
          [:> ui/InputNumber {:id "ds-port" :min 1 :max 65535 :style {:width "100%"} :value (:port form)
                             :onChange #(sync! [::s/wizard-edit :port %])}]]]])
     [:> ui/Row {:gutter 16}
      [:> ui/Col {:span (if (s/needs? t :user) 8 24)}
       [field {:label (if sqlite? "数据库文件" "数据库") :id "ds-database" :err (:database errs)
               :extra (when sqlite? "AI Plane 以只读方式打开这个文件, 服务账号必须对它可读; 运行中的实例不建议接入")}
        [:> ui/Input {:id "ds-database" :class (when sqlite? "mono")
                      :placeholder (when sqlite? "/absolute/path/to/zz-sqlite.db")
                      :value (:database form) :onChange (on :database)}]]]
      (when (s/needs? t :user)
        [:> ui/Col {:span 8}
         [field {:label "用户名" :id "ds-user" :err (:user errs) :extra (when-not (:user errs) "建议使用只读账号")}
          [:> ui/Input {:id "ds-user" :autoComplete "off" :value (:user form) :onChange (on :user)}]]])
      (when (s/needs? t :password)
        [:> ui/Col {:span 8}
         [field {:label "密码" :id "ds-password" :err (:password errs)
                 :extra (when edit-id "留空表示不修改")}
          [:> ui/Password {:id "ds-password" :autoComplete "new-password" :value (:password form) :onChange (on :password)
                           :placeholder (when edit-id "已设置")}]]])]]))

(defn- test-result [{:keys [loading? result]}]
  (cond
    loading? [:div.ds-test [:> ui/Spin {}] [:> ui/Text {:type "secondary"} " 正在连接…"]]
    (nil? result) nil
    (:ok result)
    [:> ui/Alert {:type (if (:readonly result) "success" "warning") :showIcon true
                  :title (str "连接成功 · " (:latency_ms result) " ms")
                  :description (ui/el [:div
                                       [:div (str "版本: " (:version result))]
                                       [:div (:readonly_detail result)]])}]
    :else
    [:> ui/Alert {:type "error" :showIcon true :title "连接失败" :description (:error result)}]))

(defn- summary [{:keys [form]}]
  [:> ui/Descriptions {:size "small" :column 1 :bordered true
                       :items (clj->js (cond-> [{:key "n" :label "名称" :children (:name form)}
                                                {:key "c" :label "编码" :children (:code form)}
                                                {:key "t" :label "类型" :children (s/type-label (:type form))}
                                                {:key "a" :label "地址" :children (address {:conn form})}]
                                          (s/needs? (:type form) :user)
                                          (concat [{:key "u" :label "用户名" :children (:user form)}])))}])

(defn- scan-result [{:keys [created scan]}]
  (cond
    (:loading? scan)
    [:> ui/Result {:icon (ui/el [:> ui/Spin {:size "large"}]) :title "已保存, 正在扫描表结构…"
                   :subTitle "读取表、字段、主外键与注释, 并对每张表取少量样本做字段画像"}]
    (:error scan)
    [:> ui/Result {:status "warning" :title "数据源已保存, 但扫描失败" :subTitle (:error scan)
                   :extra (ui/el [:> ui/Button {:type "primary" :onClick #(do (rf/dispatch [::s/close-wizard])
                                                                              (rf/dispatch [::ev/navigate :source {:id (:id created)}]))}
                                  "去详情页重试"])}]
    (:summary scan)
    (let [{:keys [tables columns duration_ms profile_errors]} (:summary scan)]
      [:> ui/Result {:status "success" :title (str "已接入 " (:name created))
                     :subTitle (str "扫描到 " tables " 张表、" columns " 个字段, 用时 " duration_ms " ms"
                                    (when (seq profile_errors) (str "; " (count profile_errors) " 张表未能取样")))
                     :extra (ui/el [:> ui/Button {:type "primary" :onClick #(do (rf/dispatch [::s/close-wizard])
                                                                                (rf/dispatch [::ev/navigate :source {:id (:id created)}]))}
                                    "查看表结构"])}])))

(defn wizard []
  (let [{:keys [open? step test saving? error created edit-id] :as w} @(rf/subscribe [::s/wizard])
        ok? (get-in test [:result :ok])]
    (when open?
      (if edit-id
        [:> ui/Modal {:open true :title "编辑数据源" :width 680 :destroyOnHidden true :okText "保存" :cancelText "取消"
                      :confirmLoading (boolean saving?)
                      :onOk #(rf/dispatch [::s/save-edit]) :onCancel #(rf/dispatch [::s/close-wizard])}
         [conn-form w]
         (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error}])]
        [:> ui/Modal {:open true :title "新建数据源" :width 680 :destroyOnHidden true :mask {:closable false}
                      :onCancel #(rf/dispatch [::s/close-wizard])
                      :footer (ui/el
                               (if created
                                 [:> ui/Button {:onClick #(rf/dispatch [::s/close-wizard])} "关闭"]
                                 [:> ui/Space {}
                                  (when (pos? step) [:> ui/Button {:onClick #(rf/dispatch [::s/wizard-step (dec step)])} "上一步"])
                                  (case step
                                    0 [:> ui/Button {:type "primary" :onClick #(rf/dispatch [::s/wizard-step 1])} "下一步"]
                                    1 [:> ui/Button {:type "primary" :disabled (not ok?) :onClick #(rf/dispatch [::s/wizard-step 2])} "下一步"]
                                    2 [:> ui/Button {:type "primary" :loading (boolean saving?) :onClick #(rf/dispatch [::s/create])}
                                       "保存并扫描"])]))}
         [:> ui/Steps {:size "small" :current step :class "ds-steps"
                       :items (clj->js [{:title "连接信息"} {:title "测试连接"} {:title "保存并扫描"}])}]
         (case step
           0 [conn-form w]
           1 [:div.ds-step
              [:> ui/Paragraph {:type "secondary"}
               "用填写的信息连接一次数据库, 检查账号是否只读。连接信息只用于本次测试, 保存前不会落库。"]
              [:> ui/Button {:icon (ui/i :play) :loading (boolean (:loading? test)) :onClick #(rf/dispatch [::s/test-config])}
               (if (:result test) "重新测试" "测试连接")]]
           2 (if created
               [scan-result w]
               [:div.ds-step
                [summary w]
                [:> ui/Paragraph {:type "secondary"}
                 "保存后密码以 AES-256-GCM 加密存储, 并立即扫描表结构。管理员与数据建模师默认可访问新数据源, 业务角色需在权限管理中授权。"]
                (when error [:> ui/TransientAlert {:type "error" :showIcon true :title error}])]))]))))

;; ---------------------------------------------------------------- 列表
(defn sources-page []
  (let [{:keys [items loading? error]} @(rf/subscribe [::s/sources])
        manage? @(rf/subscribe [::subs/can? "datasource.manage"])
        by-id (into {} (map (juxt :id identity)) items)
        rec #(get by-id (gobj/get % "id"))
        go! #(rf/dispatch [::ev/navigate :source {:id %}])]
    [:div.page
     [:> ui/Card {:title (ui/el [:span "数据源 " [:> ui/Text {:type "secondary"} (str (count items) " 个")]])
                  :extra (when manage?
                           (ui/el [:> ui/Button {:type "primary" :icon (ui/i :plus) :onClick #(rf/dispatch [::s/open-wizard nil])}
                                   "新建数据源"]))}
      [:> ui/Table
       {:rowKey "id" :size "middle" :loading (boolean loading?) :pagination false
        :onRow (fn [r] #js {:onClick #(go! (gobj/get r "id")) :style #js {:cursor "pointer"}})
        :dataSource (clj->js (map #(select-keys % [:id]) items))
        :locale #js {:emptyText (ui/el [:> ui/Blank {:description "还没有数据源"}])}
        :columns
        (clj->js
         [{:title "名称" :key "name"
           :render (fn [_ r] (let [d (rec r)]
                               (ui/el [:div
                                       [:a.metric-link {:href (router/href :source {:id (:id d)})
                                                        :on-click (fn [e] (.preventDefault e) (.stopPropagation e) (go! (:id d)))}
                                        (:name d)]
                                       [:div [:code (:code d)]]])))}
          {:title "类型" :key "type" :width 120 :render (fn [_ r] (ui/el [kind-tag (:type (rec r))]))}
          {:title "地址" :key "addr" :render (fn [_ r] (address (rec r)))}
          {:title "状态" :key "status" :width 200
           :render (fn [_ r] (let [d (rec r)] (ui/el [:> ui/Space {:size 4} [status d] [readonly-tag d]])))}
          {:title "表" :key "tables" :width 80 :align "right" :render (fn [_ r] (:table_count (rec r)))}
          {:title "最近扫描" :key "scan" :width 150
           :render (fn [_ r] (let [x (rec r)]
                               (if (= "running" (:scan_status x))
                                 (ui/el [:> ui/Badge {:status "processing" :text "扫描中"}])
                                 (or (fmt/datetime (:introspected_at x)) "未扫描"))))}])}]]
     [wizard]]))

;; ---------------------------------------------------------------- 详情: 表清单
(defn- tables-card [{:keys [checked tables-loading? busy q tables]} manage? ds]
  (let [visible @(rf/subscribe [::s/visible-tables])
        {:keys [table-id]} @(rf/subscribe [::s/detail])
        by-id (into {} (map (juxt :id identity)) tables)
        rec #(get by-id (gobj/get % "id"))
        n (count checked)]
    [:> ui/Card {:title (ui/el [:span "表 " [:> ui/Text {:type "secondary"} (str (count tables) " 张")]])
                 :class "ds-tables"
                 :extra (ui/el [:> ui/Tooltip {:title (when (zero? n) "先勾选要建模的表")}
                                [:> ui/Button {:type "primary" :icon (ui/i :build) :disabled (zero? n)
                                               :loading (boolean (:bootstrap busy))
                                               :onClick #(rf/dispatch [::s/bootstrap])}
                                 (if (pos? n) (str "生成语义草稿 (" n ")") "生成语义草稿")]])}
     [:> ui/Search {:id "table-search" :aria-label "搜索表" :allowClear true :placeholder "搜索表名或注释"
                    :value (or q "") :class "toolbar" :onChange #(sync! [::s/set-q (.. % -target -value)])}]
     [:> ui/Table
      {:rowKey "id" :size "small" :loading (boolean tables-loading?)
       :pagination {:pageSize 12 :hideOnSinglePage true :showSizeChanger false :size "small"}
       :rowClassName (fn [r] (if (= table-id (gobj/get r "id")) "row-active" ""))
       :rowSelection #js {:selectedRowKeys (clj->js checked) :preserveSelectedRowKeys true
                          :onChange (fn [ks] (sync! [::s/check (js->clj ks)]))
                          :getCheckboxProps (fn [r] #js {"aria-label" (str "选择 " (gobj/get r "name"))})}
       :onRow (fn [r] #js {:onClick #(rf/dispatch [::s/select-table (gobj/get r "id")]) :style #js {:cursor "pointer"}})
       :dataSource (clj->js (map (fn [t] {:id (:id t) :name (:table_name t)}) visible))
       :locale #js {:emptyText (ui/el [:> ui/Blank {:description (if (:introspected_at ds) "没有匹配的表" "尚未扫描表结构")}
                                       (when (and manage? (not (:introspected_at ds)))
                                         [:> ui/Button {:type "primary" :onClick #(rf/dispatch [::s/scan (:id ds)])} "扫描表结构"])])}
       :columns
       (clj->js
        [{:title "表" :key "name"
          :render (fn [_ r] (let [t (rec r)]
                              (ui/el [:div.table-cell
                                      [:div [:code (:table_name t)]
                                       (when (not= "public" (:schema_name t))
                                         [:> ui/Text {:type "secondary" :class "schema"} (str " " (:schema_name t))])]
                                      (when (:comment t) [:> ui/Text {:type "secondary" :class "cell-sub"} (:comment t)])])))}
         {:title "字段" :key "cols" :width 56 :align "right" :render (fn [_ r] (:column_count (rec r)))}
         {:title "状态" :key "ds" :width 96
          :render (fn [_ r] (let [t (rec r)]
                              (ui/el (if (:dataset t)
                                       [:> ui/Tooltip {:title (str "数据集 " (:dataset t))} [:> ui/Tag {:color "blue"} "已建模"]]
                                       [:> ui/Text {:type "secondary"} "—"]))))}])}]]))

;; ---------------------------------------------------------------- 详情: 字段与样例
(defn- key-tags [{:keys [is_pk fk_ref profile]}]
  [:> ui/Space {:size 2 :wrap true :class "key-tags"}
   (when is_pk [:> ui/Tag {:color "gold"} "主键"])
   (when fk_ref
     [:> ui/Tooltip {:title (str (if (= "inferred" (:fk_source profile)) "按字段命名推断的外键, 请确认: " "外键: ") fk_ref)}
      [:> ui/Tag {:color "purple" :class (when (= "inferred" (:fk_source profile)) "tag-assumed")}
       [:span.fk-ref (str (if (= "inferred" (:fk_source profile)) "推断关联 → " "声明外键 → ") fk_ref)]]])])

(defn- profile-text [{:keys [null_ratio distinct_in_sample]}]
  (str/join " · " (remove nil? [(when (some? null_ratio) (str "空值 " (js/Math.round (* 100 null_ratio)) "%"))
                                (when (some? distinct_in_sample) (str "去重 " distinct_in_sample))])))

(defn short-type
  "紧凑显示字段类型: character varying(60) → varchar(60), timestamp without time zone → timestamp。"
  [t]
  (-> (str t)
      (str/replace #"^character varying" "varchar")
      (str/replace #"^character\b" "char")
      (str/replace #" without time zone" "")
      (str/replace #" with time zone" "tz")
      (str/replace #"^double precision" "double")))

(defn- columns-table [columns]
  (let [by-name (into {} (map (juxt :column_name identity)) columns)
        rec #(get by-name (gobj/get % "name"))]
    [:> ui/Table
     {:rowKey "name" :size "small" :pagination false :scroll #js {:x 900 :y 460}
      :dataSource (clj->js (map (fn [c] {:name (:column_name c)}) columns))
      :columns
      (clj->js
       [{:title "字段" :key "name" :width 180
         :render (fn [_ r] (let [c (rec r)]
                             (ui/el [:div.table-cell [:code (:column_name c)]
                                     (when (:comment c) [:> ui/Text {:type "secondary" :class "cell-sub"} (:comment c)])])))}
        {:title "类型" :key "type" :width 130
         :render (fn [_ r] (let [c (rec r)]
                             (ui/el [:> ui/Tooltip {:title (str (:data_type c) (if (:nullable c) " · 可空" " · 非空"))}
                                     [:span.mono-sm (short-type (:data_type c))]])))}
        {:title "键" :key "key" :width 210 :render (fn [_ r] (ui/el [key-tags (rec r)]))}
        {:title "画像" :key "profile" :width 150 :render (fn [_ r] (ui/el [:span.cell-sub.nowrap (profile-text (:profile (rec r)))]))}
        {:title "样本值" :key "samples" :width 220 :ellipsis true
         :render (fn [_ r] (let [samples (get-in (rec r) [:profile :samples])]
                             (if (seq samples) (str/join "、" (take 5 samples)) "—")))}])}]))

(defn- sample-table
  "展示数据预览以及按主键或图元素标识排序的分页操作。"
  [{:keys [loading? data error table-id]}]
  (cond
    loading? [:div.ds-test [:> ui/Spin {}]]
    error [:> ui/TransientAlert {:type "error" :showIcon true :title "读取样例失败" :description error}]
    data
    (let [cols (:columns data) offset (or (:offset data) 0) limit (or (:limit data) 20)]
      [:div
       (when (seq (:sort_keys data))
         [:> ui/Tag {} (str "分页排序 · " (str/join "、" (:sort_keys data)))])
       [:> ui/Text {:type "secondary" :class "sample-sql"} [:code (:sql data)]]
       [:> ui/Table
        {:rowKey "index" :size "small" :pagination false :scroll #js {:x "max-content" :y 440}
         :dataSource (clj->js (map-indexed (fn [i row] {:index (+ offset i) :cells row}) (:rows data)))
         :columns (clj->js (map-indexed
                            (fn [i c]
                              {:title c :key c :dataIndex ["cells" i] :ellipsis true
                               :render (fn [v]
                                         (cond
                                           (nil? v) (ui/el [:span {:title "数据库空值 (NULL)" :class "sample-null"} "∅"])
                                           (= "" v) (ui/el [:span {:title "长度为零的文本" :class "sample-empty"} "空字符串"])
                                           (object? v) (js/JSON.stringify v)
                                           :else (str v)))}) cols))}]
       [:> ui/Space {:style #js {:marginTop 12}}
        [:> ui/Button {:disabled (zero? offset)
                       :onClick #(rf/dispatch [::s/load-sample table-id (max 0 (- offset limit))])} "上一页"]
        [:> ui/Text {} (str "第 " (inc (quot offset limit)) " 页 · " (count (:rows data)) " 行")]
        [:> ui/Button {:disabled (not (:has_more data))
                       :onClick #(rf/dispatch [::s/load-sample table-id (+ offset limit)])} "下一页"]
        (when-not (:pageable data) [:> ui/Text {:type "secondary"} "无可用排序键，仅显示首页"])]] )
    :else nil))

(defn- full-profile [{:keys [loading? data error]}]
  (cond
    loading? [:div.ds-test [:> ui/Spin {}] [:> ui/Text {:type "secondary"} "正在对全表做聚合统计…"]]
    error [:> ui/TransientAlert {:type "error" :showIcon true :title "全量统计失败" :description error}]
    data
    [:div
     [:> ui/Alert {:type "success" :showIcon true :style {:marginBottom 12}
                   :title (str "全表统计完成 · " (.toLocaleString (:row_count data) "zh-CN") " 行 · "
                               (:column_count data) " 列 · " (:elapsed_ms data) " ms")
                   :description "可用统计由数据源端全量聚合，不是 200 行抽样估算；不支持的指标显示为未提供。"}]
     (when-let [warnings (seq (keep (fn [c] (when (:warning c) (str (:name c) "：" (:warning c)))) (:columns data)))]
       [:> ui/Alert {:type "warning" :showIcon true :style {:marginBottom 12}
                     :title "部分字段统计受限" :description (str/join "；" warnings)}])
     [:> ui/Table
      {:rowKey "name" :size "small" :pagination false :scroll #js {:x "max-content" :y 420}
       :dataSource (clj->js (:columns data))
       :columns (clj->js
                 [{:title "字段" :dataIndex "name" :fixed "left" :width 160}
                  {:title "类型" :dataIndex "type" :width 120}
                  {:title "空值" :key "null" :width 120
                   :render (fn [_ r] (let [x (js->clj r :keywordize-keys true)]
                                       (str (:null_count x) " · " (js/Math.round (* 100 (:null_ratio x))) "%")))}
                  {:title "去重值" :dataIndex "distinct_count" :width 100}
                  {:title "最小值" :dataIndex "min" :width 130 :ellipsis true}
                  {:title "最大值" :dataIndex "max" :width 130 :ellipsis true}
                  {:title "高频值" :key "top" :width 280
                   :render (fn [_ r] (let [x (js->clj r :keywordize-keys true)]
                                       (ui/el [:> ui/Space {:size 2 :wrap true}
                                               (for [{:keys [value count]} (:top_values x)]
                                                 ^{:key (str value)} [:> ui/Tag {} (str value " ×" count)])])))}])}]]
    :else nil))

(defn- table-card [{:keys [table table-loading? sample profile tab]}]
  (cond
    (nil? table) [:> ui/Card {:loading (boolean table-loading?)} [:> ui/Blank {:description "选择左侧的表查看字段"}]]
    (:error table) [:> ui/Card {} [:> ui/TransientAlert {:type "error" :showIcon true :title (:error table)}]]
    :else
    [:> ui/Card {:loading (boolean (and table-loading? (nil? (:columns table))))
                 :title (ui/el [:span [:code (str (:schema_name table) "." (:table_name table))]
                                (when (:comment table) [:> ui/Text {:type "secondary"} (str "  " (:comment table))])])
                 :extra (when (:row_estimate table)
                          (ui/el [:> ui/Text {:type "secondary"} (str "约 " (.toLocaleString (:row_estimate table) "zh-CN") " 行")]))}
     [:> ui/Tabs {:activeKey tab :onChange #(rf/dispatch [::s/set-tab %])
                  :items (clj->js [{:key "columns" :label (str "字段 (" (count (:columns table)) ")")
                                    :children (ui/el [columns-table (:columns table)])}
                                   {:key "sample" :label "样例数据"
                                    :children (ui/el [sample-table sample])}
                                   {:key "profile" :label "全量数据画像"
                                    :children (ui/el [full-profile profile])}])}]]))

;; ---------------------------------------------------------------- 详情: 生成结果
(def kind-names {"dataset" "数据集" "dimension" "维度" "relationship" "关系"})

(defn- bootstrap-result [{:keys [created inferred_relationships skipped measures]}]
  (let [groups (group-by :kind created)
        english (vec (for [{:keys [kind ref label]} created
                           :when (and (#{"dataset" "dimension"} kind) (l/needs-label? label))]
                       ref))]
    [:> ui/Modal {:open true :width 720 :title "语义草稿已生成" :onCancel #(rf/dispatch [::s/close-result])
                  :footer (ui/el [:> ui/Space {}
                                  [:> ui/Button {:onClick #(rf/dispatch [::s/close-result])} "关闭"]
                                  [:> ui/Button {:type "primary"
                                                 :onClick #(do (rf/dispatch [::s/close-result])
                                                               (rf/dispatch [::ev/navigate :datasets {}]))}
                                   "查看并调整数据集"]])}
     [:div.bootstrap-result
      (if (seq created)
        [:> ui/Alert {:type "success" :showIcon true
                      :title (str "新建 " (count created) " 个草稿对象: "
                                  (str/join "、" (for [k ["dataset" "dimension" "relationship"] :when (groups k)]
                                                  (str (count (groups k)) " 个" (kind-names k)))))
                      :description "草稿只在工作区, 发布后才对问数生效。请检查标签 (没有注释的字段用了英文名)、维度类型和关系。"
                      :action (when (seq english)
                                (ui/el [:> ui/Button {:size "small" :icon (ui/i :edit) :onClick #(rf/dispatch [::l/open english])}
                                        (str "补全中文名称 (" (count english) ")")]))}]
        [:> ui/TransientAlert {:type "info" :showIcon true :title "没有新建对象" :description "所选的表都已建模。"}])
      (for [k ["dataset" "dimension" "relationship"] :when (groups k)]
        ^{:key k}
        [:div.result-group
         [:> ui/Text {:strong true} (kind-names k)]
         [:div (for [{:keys [ref label]} (groups k)]
                 ^{:key ref} [:> ui/Tooltip {:title ref} [:> ui/Tag {} label]])]])
      (when (seq inferred_relationships)
        [:> ui/Alert {:type "warning" :showIcon true :title "以下关系按字段命名推断 (数据库没有声明外键), 请确认"
                      :description (str/join "、" inferred_relationships)}])
      (when (seq skipped)
        [:> ui/Text {:type "secondary"}
         (str "已建模, 跳过: " (str/join "、" (map :ref skipped)))])
      (when (seq measures)
        [:div.result-group
         [:> ui/Text {:strong true} "可作为指标的数值字段"]
         [:> ui/Paragraph {:type "secondary" :class "cell-sub"} "指标需要业务口径 (聚合方式、过滤条件), 系统不自动创建。点击字段从它开始定义:"]
         [:div (for [{:keys [dataset column label] :as m} measures]
                 ^{:key (str dataset column)}
                 [:> ui/Button {:size "small" :class "measure-btn" :icon (ui/i :plus)
                                :onClick #(rf/dispatch [::s/define-metric m])}
                  (str label (when (not= label column) (str " · " column)))])]])]]))

;; ---------------------------------------------------------------- 详情: 扫描记录与表结构变化
(defn change-text
  "扫描摘要里的变化计数 → “新增 1 张表、删除 2 个字段…”。"
  [{:keys [tables_added tables_removed columns_added columns_removed columns_changed]}]
  (str/join "、" (for [[xs t] [[tables_added "新增 %d 张表"] [tables_removed "删除 %d 张表"] [columns_added "新增 %d 个字段"]
                               [columns_removed "删除 %d 个字段"] [columns_changed "%d 个字段类型变化"]]
                       :when (seq xs)]
                   (str/replace t "%d" (str (count xs))))))

(def impact-kinds {"dataset" ["数据集" "gold"] "dimension" ["维度" "green"] "relationship" ["关系" "blue"] "metric" ["指标" "purple"]})

(defn- scan-changes-modal [{:keys [scan-view]}]
  (let [{:keys [changes impacts evolution started_at started_by]} scan-view
        {:keys [tables_added tables_removed columns_added columns_removed columns_changed]} changes
        tbl (fn [{:keys [schema table]}] (str schema "." table))
        section (fn [title xs render]
                  (when (seq xs)
                    [:div.result-group [:> ui/Text {:strong true} (str title " (" (count xs) ")")]
                     [:div (for [x xs] ^{:key (pr-str x)} [:> ui/Tag {} (render x)])]]))]
    (when scan-view
      [:> ui/Modal {:open true :width 760 :title "表结构变化" :footer nil :onCancel #(rf/dispatch [::s/view-scan nil])
                 :styles #js {:body #js {:maxHeight "calc(100vh - 200px)" :overflowY "auto"}}}
       [:div.bootstrap-result
        [:> ui/Text {:type "secondary"} (str (fmt/datetime started_at) " · " started_by " 发起的扫描, 与上一次扫描相比")]
        (if (empty? (remove empty? (vals changes)))
          [:> ui/Alert {:type "success" :showIcon true :title "表结构没有变化"}]
          [:<>
           (section "新增的表" tables_added tbl)
           (section "删除的表" tables_removed tbl)
           (section "新增的字段" columns_added #(str (:table %) "." (:column %) " " (:data_type %)))
           (section "删除的字段" columns_removed #(str (:table %) "." (:column %)))
           (section "类型变化" columns_changed #(str (:table %) "." (:column %) ": " (:before %) " → " (:after %)
                                                    (when (not= (:pk_before %) (:pk_after %)) (if (:pk_after %) " (变为主键)" " (不再是主键)"))))])
        (if (seq impacts)
          [:<>
           [:> ui/Alert {:type "warning" :showIcon true :title (str (count impacts) " 个语义对象受影响")
                         :description "它们引用的表或字段变了: 请在数据集页修改或废弃, 否则发布校验 (编译与 EXPLAIN) 会失败; 新增的表可以勾选后生成草稿。"}]
           [:> ui/Table {:size "small" :pagination #js {:pageSize 10 :hideOnSinglePage true :size "small"} :rowKey "ref"
                         :dataSource (clj->js impacts)
                         :columns (clj->js [{:title "对象" :key "o"
                                             :render (fn [_ r] (let [[k c] (impact-kinds (gobj/get r "kind"))]
                                                                 (ui/el [:span [:> ui/Tag {:color c} k]
                                                                         (when (not= (gobj/get r "label") (gobj/get r "ref")) (str (gobj/get r "label") " "))
                                                                         [:code (gobj/get r "ref")]])))}
                                            {:title "原因" :dataIndex "reason"}
                                            {:title "" :key "go" :width 90
                                             :render (fn [_ r] (ui/el [:> ui/Button {:size "small" :type "link"
                                                                                     :onClick #(do (rf/dispatch [::s/view-scan nil])
                                                                                                   (if (= "metric" (gobj/get r "kind"))
                                                                                                     (rf/dispatch [::ev/navigate :metric {:ref (gobj/get r "ref")}])
                                                                                                     (rf/dispatch [::ev/navigate :datasets {}])))}
                                                                       "去处理"]))}])}]]
          (when (seq (remove empty? (vals changes)))
            [:> ui/Alert {:type "info" :showIcon true :title "已建模的对象都不受影响"}]))
        (when (seq (remove empty? (vals changes)))
          [:> ui/Card {:size "small" :title "动态本体演进提案"}
           (if evolution
             [:div
              [:> ui/Alert {:type (if (:requires_review evolution) "warning" "success") :showIcon true
                            :title (if (:requires_review evolution) "需要人工复核后进入本体草稿" "变化不会破坏现有本体")
                            :description (str "受影响对象 " (count (:affected_refs evolution)) " 个；系统不会绕过草稿、发布和回滚流程。") }]
              (into [:> ui/Space {:orientation "vertical" :style {:width "100%"}}]
                    (for [{:keys [action count message]} (:steps evolution)]
                      ^{:key action} [:> ui/Alert {:type "info" :showIcon true
                                                   :title message :description (str count " 项") }]))
              [:> ui/Button {:type "primary" :icon (ui/i :graph)
                             :onClick #(do (rf/dispatch [::s/view-scan nil])
                                           (rf/dispatch [::ev/navigate :ontology {}]))}
               "进入动态本体复核"]]
             [:div.boot [:> ui/Spin {:size "small"}] " 正在生成演进提案…"])])]])))

(def scan-status {"running" ["processing" "扫描中"] "succeeded" ["success" "完成"] "failed" ["error" "失败"]})

(defn- scans-modal [{:keys [scans scans-open?]}]
  (when scans-open?
    [:> ui/Modal {:open true :width 760 :title "扫描记录" :footer nil :onCancel #(rf/dispatch [::s/show-scans false])
                 :styles #js {:body #js {:maxHeight "calc(100vh - 200px)" :overflowY "auto"}}}
     [:> ui/Table
      {:size "small" :pagination #js {:pageSize 10 :hideOnSinglePage true :size "small"} :rowKey "id"
       :dataSource (clj->js (map #(select-keys % [:id]) scans))
       :columns
       (let [by (into {} (map (juxt :id identity)) scans) rec #(get by (gobj/get % "id"))]
         (clj->js
          [{:title "开始" :key "at" :width 140 :render (fn [_ r] (fmt/datetime (:started_at (rec r))))}
           {:title "发起人" :key "by" :width 130 :render (fn [_ r] (or (:started_by (rec r)) "系统 (定时)"))}
           {:title "状态" :key "s" :width 80 :render (fn [_ r] (let [[b t] (scan-status (:status (rec r)))] (ui/el [:> ui/Badge {:status b :text t}])))}
           {:title "结果" :key "r"
            :render (fn [_ r] (let [{:keys [summary error changes]} (rec r)]
                                (cond error error
                                      summary (str (:tables summary) " 张表, " (:columns summary) " 个字段"
                                                   (cond (nil? changes) " (首次扫描)"
                                                         (pos? (:changes summary 0)) (str "; " (change-text changes))
                                                         :else "; 结构无变化"))
                                      :else "…")))}
           {:title "" :key "v" :width 90
            :render (fn [_ r] (let [x (rec r)]
                                (when (:changes x)
                                  (ui/el [:> ui/Button {:size "small" :type "link" :onClick #(do (rf/dispatch [::s/show-scans false])
                                                                                                 (rf/dispatch [::s/view-scan x]))}
                                          "看变化"]))))}]))}]]))

(defn- latest-scan-alert [{:keys [scans busy]}]
  (let [latest (first scans)]
    (cond
      (:scan busy) [:> ui/Alert {:type "info" :showIcon true :class "page-alert" :title "正在扫描表结构 (后台进行, 可以离开页面)"
                                 :icon (ui/el [:> ui/Spin {:size "small"}])}]
      (= "failed" (:status latest))
      [:> ui/Alert {:type "error" :showIcon true :class "page-alert" :title (str "最近一次扫描失败: " (:error latest))
                    :action (ui/el [:> ui/Button {:size "small" :onClick #(rf/dispatch [::s/show-scans true])} "扫描记录"])}]
      (pos? (get-in latest [:summary :changes] 0))
      [:> ui/Alert {:type "warning" :showIcon true :class "page-alert"
                    :title (str "最近一次扫描 (" (fmt/datetime (:finished_at latest)) ") 发现表结构变化: " (change-text (:changes latest)))
                    :description (when (seq (:impacts latest)) (str (count (:impacts latest)) " 个语义对象受影响, 需要处理"))
                    :action (ui/el [:> ui/Space {:orientation "vertical"}
                                    [:> ui/Button {:size "small" :type "primary" :onClick #(rf/dispatch [::s/view-scan latest])} "查看变化"]
                                    [:> ui/Button {:size "small" :onClick #(rf/dispatch [::s/show-scans true])} "扫描记录"]])}]
      :else nil)))

;; ---------------------------------------------------------------- 详情页
(defn source-page [id]
  (let [{:keys [ds error busy result] :as d} @(rf/subscribe [::s/detail])
        manage? @(rf/subscribe [::subs/can? "datasource.manage"])]
    (cond
      (and error (nil? ds)) [:> ui/Result {:status "404" :title "数据源不存在" :subTitle error
                                           :extra (ui/el [:> ui/Button {:onClick #(rf/dispatch [::ev/navigate :sources {}])} "返回列表"])}]
      (or (nil? ds) (not= (str (:id ds)) (str id))) [:div.page [:> ui/Card {:loading true}]]
      :else
      [:div.page
       [:div.page-head
        [:> ui/Button {:type "text" :icon (ui/i :back) :aria-label "返回数据源列表"
                       :onClick #(rf/dispatch [::ev/navigate :sources {}])}]
        [:h2.page-title (:name ds)]
        [:code (:code ds)]
        [kind-tag (:type ds)]
        [status ds]
        [readonly-tag ds]
        [:span.grow]
        (when manage?
          [:> ui/Space {}
           [:> ui/Button {:icon (ui/i :edit) :onClick #(rf/dispatch [::s/open-wizard ds])} "编辑"]
           [:> ui/Button {:icon (ui/i :play) :loading (boolean (:test busy)) :onClick #(rf/dispatch [::s/test-saved (:id ds)])} "测试连接"]
           [:> ui/Popconfirm {:title "重新扫描表结构?" :description "会替换已保存的表与字段信息, 不影响已建模的语义对象。"
                              :okText "扫描" :cancelText "取消" :onConfirm #(rf/dispatch [::s/scan (:id ds)])}
            [:> ui/Button {:icon (ui/i :reload) :loading (boolean (:scan busy))}
             (cond (:scan busy) "扫描中…" (:introspected_at ds) "重新扫描" :else "扫描表结构")]]
           [:> ui/Popconfirm {:title "删除这个数据源?"
                              :description "同时删除扫描结果与授权; 问数记录保留。仍有数据集使用它时无法删除。"
                              :okText "删除" :okButtonProps #js {:danger true} :cancelText "取消"
                              :onConfirm #(rf/dispatch [::s/delete (:id ds)])}
            [:> ui/Button {:danger true :icon (ui/i :delete) :loading (boolean (:delete busy))} "删除"]]])]
       (when (and (= "error" (:status ds)) (:last_error ds))
         [:> ui/Alert {:type "error" :showIcon true :class "page-alert" :title "最近一次连接失败" :description (:last_error ds)}])
       (when-let [r (:connection-test d)]
         [test-result {:result r}])
       [latest-scan-alert d]
       [:> ui/Card {:size "small"}
        [:> ui/Descriptions {:size "small" :column 4
                             :items (clj->js [{:key "a" :label "地址" :children (str (get-in ds [:conn :host]) ":" (get-in ds [:conn :port]))}
                                              {:key "d" :label "数据库" :children (get-in ds [:conn :database])}
                                              {:key "u" :label "用户名" :children (get-in ds [:conn :user])}
                                              {:key "p" :label "密码" :children (if (:has_password ds) "已设置 (加密存储)" "未设置")}
                                              {:key "r" :label "单次最多返回" :children (str (:max_rows ds) " 行")}
                                              {:key "t" :label "查询超时" :children (str (/ (:timeout_ms ds) 1000) " 秒")}
                                              {:key "c" :label "最近检测" :children (or (fmt/datetime (:last_checked_at ds)) "—")}
                                              {:key "s" :label "最近扫描"
                                               :children (ui/el [:span (or (fmt/datetime (:introspected_at ds)) "未扫描")
                                                                 (when (seq (:scans d))
                                                                   [:> ui/Button {:type "link" :size "small" :onClick #(rf/dispatch [::s/show-scans true])}
                                                                    "扫描记录"])])}])}]]
       [:> ui/Row {:gutter 16 :align "top"}
        [:> ui/Col {:xs 24 :xl 9} [tables-card d manage? ds]]
        [:> ui/Col {:xs 24 :xl 15} [table-card d]]]
       (when result [bootstrap-result result])
       [scan-changes-modal d]
       [scans-modal d]
       [wizard]])))
