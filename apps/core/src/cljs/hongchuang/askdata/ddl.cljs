(ns hongchuang.askdata.ddl
  "智能建表页状态 (06 §4, 指标 3): 目标数据源 + 自然语言描述/数据样本 → 逻辑 IR → 目标库 DDL
   → 预检 (dry-run) → 确认执行 → 回读。方言由目标数据源的类型决定, 与 ddl/compile.py 的 TARGETS 一致。"
  (:require
   [clojure.string :as str]
   [re-frame.core :as rf]))

(defn- err-msg [e]
  (or (get-in e [:error :message]) (when (:humanized e) "请求参数不正确") "请求失败"))

(def target-label
  {"postgresql" "PostgreSQL" "mysql" "MySQL" "dameng" "达梦 DM8"
   "kingbase" "金仓 KingbaseES" "neo4j" "Neo4j · Cypher"})

(def blank
  {:mode :intent
   :ds-id nil :intent "" :sample "" :table "" :schema_name ""
   :draft nil :drafting? false
   :preview nil :previewing? false
   :result nil :applying? false
   :error nil})

(defn- invalidate
  "输入或目标变化后, 旧的草案/预检/执行结果都作废, 避免拿过期语句去执行。"
  [p]
  (merge p {:draft nil :preview nil :result nil :error nil}))

(defn parse-sample
  "把粘贴的 CSV/TSV 或 JSON 对象数组解析成 {:columns :rows}; 不合法时返回 {:error 说明}。"
  [text]
  (let [t (str/trim (or text ""))]
    (cond
      (str/blank? t) {:error "先粘贴数据样本"}
      (str/starts-with? t "[")
      (try
        (let [rows (js->clj (js/JSON.parse t))
              rows (if (and (map? rows) (vector? (:data rows))) (:data rows) rows)
              ks (vec (distinct (mapcat keys rows)))]
          (if (empty? ks)
            {:error "JSON 数组里没有字段, 需要形如 [{\"batch_no\": \"B001\"}]"}
            {:columns (mapv str ks)
             :rows (mapv (fn [m] (mapv #(get m %) ks)) rows)}))
        (catch :default _ {:error "JSON 解析失败: 需要对象数组, 例如 [{\"batch_no\": \"B001\", \"qty\": 3}]"}))
      :else
      (let [lines (->> (str/split-lines t) (map str/trim) (remove str/blank?))
            sep (if (str/includes? (first lines) "\t") #"\t" #",")
            cells (mapv #(mapv str/trim (str/split % sep)) lines)]
        (if (< (count cells) 2)
          {:error "样本至少要有表头 + 1 行数据"}
          {:columns (first cells) :rows (vec (rest cells))})))))

;; ---------------------------------------------------------------- 输入
(rf/reg-event-fx
 ::init
 (fn [{:keys [db]} _]
   {:db (update db :ddl #(or % blank))
    :dispatch [:hongchuang.askdata.sources/load-list]}))

(rf/reg-event-db
 ::set-mode
 (fn [db [_ m]]
   (update db :ddl #(invalidate (assoc (or % blank) :mode m)))))

(rf/reg-event-db
 ::set-ds
 (fn [db [_ id]]
   (update db :ddl #(assoc (invalidate (or % blank)) :ds-id id))))

(rf/reg-event-db
 ::set-input
 (fn [db [_ k v]]
   (update db :ddl #(assoc (invalidate (or % blank)) k v))))

(rf/reg-event-db
 ::reset
 (fn [db _]
   (update db :ddl #(select-keys (or % blank) [:mode]))))

;; ---------------------------------------------------------------- 草案
(rf/reg-event-fx
 ::draft
 (fn [{:keys [db]} _]
   (let [p (or (:ddl db) blank)
         sample (when (= :sample (:mode p)) (parse-sample (:sample p)))
         body (cond-> {:table (not-empty (str/trim (:table p)))
                       :schema_name (not-empty (str/trim (:schema_name p)))}
                (= :intent (:mode p)) (assoc :intent (str/trim (:intent p)))
                (= :sample (:mode p)) (assoc :sample (dissoc sample :error)))]
     (cond
       (nil? (:ds-id p)) {:toast [:warning "先选择目标数据源"]}
       (and (= :intent (:mode p)) (str/blank? (:intent p))) {:toast [:warning "先写一段建表需求"]}
       (and (= :sample (:mode p)) (:error sample)) {:toast [:warning (:error sample)]}
       :else
       {:db (update db :ddl merge {:drafting? true :error nil :draft nil :preview nil :result nil})
        :http {:method "POST" :url (str "/datasources/" (:ds-id p) "/ddl/draft")
               :body body :on-ok [::drafted] :on-err [::failed :drafting?]}}))))

(rf/reg-event-fx
 ::drafted
 (fn [{:keys [db]} [_ r]]
   (let [n (count (:ddl r))
         t (get target-label (:target r) (:target r))
         src (get-in r [:meta :source])]
     {:db (update db :ddl merge {:drafting? false :draft r})
      :toast [:success (str "已生成 " n " 条 " t " 语句" (when (= "sample" src) " (按样本推断)"))]})))

;; ---------------------------------------------------------------- 预检 / 执行
(rf/reg-event-fx
 ::preview
 (fn [{:keys [db]} _]
   (let [p (or (:ddl db) blank)]
     (if-let [ir (get-in p [:draft :ir])]
       {:db (update db :ddl merge {:previewing? true :error nil :preview nil :result nil})
        :http {:method "POST" :url (str "/datasources/" (:ds-id p) "/ddl/apply")
               :body {:ir ir :dry_run true} :on-ok [::previewed] :on-err [::failed :previewing?]}}
       {:toast [:warning "先生成建表语句"]}))))

(rf/reg-event-fx
 ::previewed
 (fn [{:keys [db]} [_ r]]
   {:db (update db :ddl merge {:previewing? false :preview r})
    :toast [:success (str "预检通过: " (count (:statements r)) " 条语句, 未执行")]}))

(rf/reg-event-fx
 ::apply
 (fn [{:keys [db]} _]
   (let [p (or (:ddl db) blank)]
     (cond
       (nil? (get-in p [:draft :ir])) {:toast [:warning "先生成建表语句"]}
       (nil? (:preview p)) {:toast [:warning "先预检 (dry-run), 确认语句无误后再执行"]}
       :else
       {:db (update db :ddl merge {:applying? true :error nil :result nil})
        :http {:method "POST" :url (str "/datasources/" (:ds-id p) "/ddl/apply")
               :body {:ir (get-in p [:draft :ir]) :dry_run false :confirm true}
               :on-ok [::applied] :on-err [::failed :applying?]}}))))

(rf/reg-event-fx
 ::applied
 (fn [{:keys [db]} [_ r]]
   {:db (update db :ddl merge {:applying? false :result r})
    :toast [(if (get-in r [:readback :ok]) :success :warning)
            (str "已执行 " (:executed r) " 条语句"
                 (if (get-in r [:readback :ok]) ", 回读校验通过" ", 回读校验未通过"))]}))

(rf/reg-event-fx
 ::failed
 (fn [{:keys [db]} [_ flag e]]
   (let [msg (err-msg e)]
     {:db (update db :ddl merge {flag false :error msg})
      :toast [:error msg]})))

;; ---------------------------------------------------------------- subs
(rf/reg-sub ::state (fn [db _] (:ddl db)))
