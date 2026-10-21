(ns hongchuang.askdata.semantic.service
  "语义模型的发布 / 回滚 / 试算 (01 §4, 06 §3.2 §3.6)。"
  (:require
   [clojure.string :as str]
   [hongchuang.askdata.ai.client :as ai]
   [hongchuang.askdata.ask :as ask]
   [hongchuang.askdata.plan.schema :as schema]
   [hongchuang.askdata.plan.sign :as sign]
   [hongchuang.askdata.policy :as policy]
   [hongchuang.askdata.semantic.release :as rel]
   [hongchuang.askdata.semantic.workspace :as ws]
   [jsonista.core :as json])
  (:import
   (java.time LocalDate ZoneId)))

(def tenant-id ws/tenant-id)

(defn- audit! [query-fn user action object-id detail]
  (query-fn :audit! {:tenant_id tenant-id :actor_id (:id user) :action action :object_type "model_release"
                     :object_id (str object-id) :detail (json/write-value-as-string detail) :trace_id nil}))

(defn- fail [status code message & {:as extra}]
  (throw (ex-info message (merge {:status status :code code} extra))))

(defn active-snapshot [{:keys [releases]}]
  (let [id (rel/active-id releases tenant-id)]
    (when id (:snapshot (rel/model-of releases id)))))

(defn changes
  "工作区相对当前生效版本的变更。"
  [{:keys [query-fn] :as deps}]
  (let [d (ws/diff (dissoc (active-snapshot deps) :release :security) (ws/snapshot query-fn))]
    (assoc d :count (+ (count (:added d)) (count (:removed d)) (count (:changed d))))))

(defn release-diff
  "版本对比 (06 §3.6): 版本 id 相对 against (\"previous\" = 上一个版本, 默认; 或另一个版本 id), 或 against = \"workspace\"
  时看工作区相对该版本改了什么。→ {:base {:id :version_label} :target {...} :added :removed :changed :count}"
  [{:keys [query-fn releases] :as deps} release-id against]
  (let [rows (query-fn :list-releases {:tenant_id tenant-id})
        row (fn [id] (some #(when (= id (:id %)) %) rows))
        target (or (row release-id) (fail 404 "release.not_found" "版本不存在"))
        snap-of (fn [id] (dissoc (:snapshot (rel/model-of releases id)) :release :security))
        [base-row old new]
        (cond
          (= "workspace" against) [target (snap-of release-id) (ws/snapshot query-fn)]
          (or (nil? against) (= "previous" against))
          (let [prev (first (filter #(< (:id %) release-id) rows))]      ; rows 按 id 倒序
            [prev (if prev (snap-of (:id prev)) {}) (snap-of release-id)])
          :else (let [bid (or (parse-long (str against)) (fail 422 "release.against" "against 须为 previous、workspace 或版本 id"))
                      b (or (row bid) (fail 404 "release.not_found" "对比的版本不存在"))]
                  [b (snap-of bid) (snap-of release-id)]))
        d (ws/diff-detail old new)
        brief #(select-keys % [:id :version_label :published_at :notes])]
    (assoc d
           :base (some-> base-row brief)
           :target (if (= "workspace" against) {:id nil :version_label "工作区"} (brief target))
           :count (+ (count (:added d)) (count (:removed d)) (count (:changed d))))))

(defn validate-workspace [{:keys [query-fn ai]} {:keys [explain] :or {explain true}}]
  (let [snap (ws/snapshot query-fn)
        local (ws/local-errors snap)]
    (if (seq local)
      {:ok false :errors local :warnings []}
      (ai/validate-model! ai {:snapshot snap :explain explain}))))

(defn- next-label [query-fn]
  (let [today (str (LocalDate/now (ZoneId/of "Asia/Shanghai")))
        n (count (filter #(str/starts-with? (str (:version_label %)) today)
                         (query-fn :list-releases {:tenant_id tenant-id})))]
    (str today "-" (inc n))))

(defn- matches-workspace?
  "版本快照与当前工作区是否一致 (对象级 diff 为空)。候选版本激活时, 一致才把工作区对象标为已发布。"
  [query-fn release-id]
  (when-let [{:keys [snapshot]} (query-fn :get-release-snapshot {:tenant_id tenant-id :id release-id})]
    (let [d (ws/diff (dissoc (ws/->data snapshot) :release :security) (ws/snapshot query-fn))]
      (every? empty? [(:added d) (:changed d) (:removed d)]))))

(defn publish!
  "校验 → 快照 → 写入 model_release → 激活。任何校验错误都阻止发布。
  activate = false 时只生成候选版本 (不影响问数), 用于发布前评测; 评测后用 activate! 激活。"
  [{:keys [query-fn ai] :as deps} user {:keys [version_label notes activate] :or {activate true}}]
  (let [snap (ws/snapshot query-fn {:notes notes})
        local (ws/local-errors snap)
        _ (when (seq local) (fail 422 "model.invalid" "语义模型校验未通过" :errors local))
        remote (ai/validate-model! ai {:snapshot snap :explain true})
        _ (when-not (:ok remote) (fail 422 "model.invalid" "语义模型校验未通过" :errors (:errors remote)))
        label (if (str/blank? version_label) (next-label query-fn) (str/trim version_label))
        _ (when (query-fn :find-release-by-label {:tenant_id tenant-id :version_label label})
            (fail 409 "release.label_conflict" (str "版本号已存在: " label)))
        snap (assoc snap :release {:version_label label :protocol "1.0" :notes notes})
        {:keys [id]} (query-fn :insert-release! {:tenant_id tenant-id :version_label label
                                                 :snapshot (json/write-value-as-string snap)
                                                 :snapshot_hash (ws/snapshot-hash snap)
                                                 :notes notes
                                                 :validation (json/write-value-as-string remote)
                                                 :published_by (:id user)})]
    (when activate
      (query-fn :set-active-release! {:tenant_id tenant-id :release_id id :switched_by (:id user)})
      (query-fn :mark-release-activated! {:tenant_id tenant-id :id id})
      (query-fn :mark-objects-ready! {:tenant_id tenant-id}))
    (audit! query-fn user "model.publish" id {:version_label label :notes notes :activated (boolean activate)})
    {:release_id id :version_label label :activated (boolean activate) :warnings (:warnings remote)}))

(defn activate! [{:keys [query-fn releases]} user release-id]
  (when-not (rel/model-of releases release-id)
    (fail 404 "release.not_found" "版本不存在"))
  (query-fn :set-active-release! {:tenant_id tenant-id :release_id release-id :switched_by (:id user)})
  (query-fn :mark-release-activated! {:tenant_id tenant-id :id release-id})
  ;; 评测后激活的候选版本: 工作区没再改过时, 草稿对象随之标为已发布
  (when (matches-workspace? query-fn release-id)
    (query-fn :mark-objects-ready! {:tenant_id tenant-id}))
  (audit! query-fn user "release.activate" release-id {})
  {:release_id release-id})

(def time-presets
  {"this_year" {:type "to_date" :unit "year"}
   "last_month" {:type "relative" :unit "month" :offset -1 :count 1}
   "last_quarter" {:type "relative" :unit "quarter" :offset -1 :count 1}
   "last_12_months" {:type "relative" :unit "month" :offset -12 :count 12}
   "last_year" {:type "relative" :unit "year" :offset -1 :count 1}})

(defn preview!
  "用编辑中的指标 (未保存也可) 在工作区快照上试算。仍走计划校验、权限审批与签名。"
  [{:keys [query-fn ai signer releases]} user {:keys [metric dimension time grain]}]
  (let [shape (ws/shape-errors "metric" metric)
        _ (when (seq shape) (fail 422 (:code (first shape)) (:message (first shape))))
        snap (ws/snapshot query-fn {:override metric})
        own-errors (filter #(= (:ref metric) (:ref %)) (ws/local-errors snap))
        _ (when (seq own-errors) (fail 422 (:code (first own-errors)) (:message (first own-errors)) :errors own-errors))
        model (rel/index-model 0 snap)
        release-id (or (rel/active-id releases tenant-id) 1)
        ref (:ref metric)
        plan {:version "1.0" :intent "metric_query" :question (str "试算：" (:label metric)) :release_id release-id
              :metrics [{:ref ref}] :dimensions (if (str/blank? dimension) [] [{:ref dimension}])
              :time {:dimension nil :range (get time-presets time (time-presets "this_year"))
                     :grain (when-not (str/blank? grain) grain)}
              :filters [] :compare [] :having []
              :order_by (cond (not (str/blank? dimension)) [{:ref ref :dir "desc"}] :else [])
              :limit 50 :detail nil :clarify nil :reject nil :assumptions [] :evidence [] :confidence 1.0}
        errs (schema/validate plan #(rel/has-ref? model %))
        _ (when (seq errs) (fail 422 (:code (first errs)) (:message (first errs))))
        decision (policy/approve model user (ask/load-policies query-fn tenant-id) plan)
        _ (when (= :denied (:decision decision)) (fail 403 "policy_denied" (:message decision)))
        approved {:run_id (ask/new-id "preview") :as_of (str (ask/today)) :user_id (:id user) :release_id release-id
                  :injected_filters (:injected decision) :column_masks [] :datasource_ids []
                  :plan_hash (sign/plan-hash plan)}]
    (ai/preview! ai (sign/sign signer {:plan plan :approved approved :snapshot snap}))))
