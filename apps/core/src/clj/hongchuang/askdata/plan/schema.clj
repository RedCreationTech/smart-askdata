(ns hongchuang.askdata.plan.schema
  "QueryPlan 1.0 的 Malli schema (02 §5)。与 AI Plane 的 Pydantic 模型由 contracts/queryplan 契约测试对齐。

  Core 侧执行 V1 (结构) 与 V2 (引用存在); V3–V9 由 AI Plane 在规划与执行前各校验一次。"
  (:require
   [clojure.string :as str]
   [malli.core :as m]
   [malli.error :as me]))

(def Ref [:re #"^(metric|dim)\.[a-z][a-z0-9_]*$"])
(def DatasetRef [:re #"^ds\.[a-z][a-z0-9_]*$"])
(def Unit [:enum "day" "week" "month" "quarter" "year"])
(def IsoDate [:re #"^\d{4}-\d{2}-\d{2}$"])

(def TimeRange
  [:multi {:dispatch :type}
   ["relative" [:map {:closed true} [:type :string] [:unit Unit] [:offset :int] [:count [:int {:min 1}]]]]
   ["to_date" [:map {:closed true} [:type :string] [:unit Unit]]]
   ["absolute" [:map {:closed true} [:type :string] [:start IsoDate] [:end IsoDate]]]
   ["all" [:map {:closed true} [:type :string]]]])

(def Filter
  [:map {:closed true}
   [:ref Ref]
   [:op [:enum "=" "!=" "in" "not_in" ">" ">=" "<" "<=" "between" "like" "is_null" "not_null"]]
   [:values {:optional true} [:vector :any]]])

(def RefItem [:map {:closed true} [:ref Ref]])

(def Clarify
  [:map {:closed true}
   [:reason [:enum "ambiguous_term" "missing_value" "missing_metric" "low_confidence"]]
   [:question :string]
   [:options {:optional true} [:vector [:map {:closed true} [:label :string]
                                        [:description {:optional true} [:maybe :string]]
                                        [:patch :map]]]]
   [:partial_plan {:optional true} [:maybe :map]]])

(def Reject
  [:map {:closed true}
   [:reason [:enum "undefined_metric" "write_operation" "out_of_scope" "policy_denied"]]
   [:message :string]
   [:suggestions {:optional true} [:vector :string]]])

(def QueryPlan
  [:map {:closed true}
   [:version [:= "1.0"]]
   [:intent [:enum "metric_query" "detail_query" "clarify" "reject"]]
   [:question :string]
   [:release_id pos-int?]
   [:metrics {:optional true} [:vector {:max 5} RefItem]]
   [:dimensions {:optional true} [:vector {:max 4} RefItem]]
   [:time {:optional true} [:maybe [:map {:closed true}
                                    [:dimension {:optional true} [:maybe Ref]]
                                    [:range TimeRange]
                                    [:grain {:optional true} [:maybe Unit]]]]]
   [:filters {:optional true} [:vector Filter]]
   [:compare {:optional true} [:vector [:map {:closed true} [:type [:enum "yoy" "mom" "pop" "share"]]]]]
   [:having {:optional true} [:vector [:map {:closed true} [:metric Ref]
                                       [:op [:enum "=" "!=" ">" ">=" "<" "<="]] [:value number?]]]]
   [:order_by {:optional true} [:vector [:map {:closed true} [:ref Ref] [:dir {:optional true} [:enum "asc" "desc"]]]]]
   [:limit {:optional true} [:int {:min 1 :max 50000}]]
   [:detail {:optional true} [:maybe [:map {:closed true} [:entity DatasetRef] [:fields [:vector Ref]]
                                      [:max_rows {:optional true} [:int {:min 1 :max 1000}]]]]]
   [:clarify {:optional true} [:maybe Clarify]]
   [:reject {:optional true} [:maybe Reject]]
   [:assumptions {:optional true} [:vector [:map {:closed true} [:field :string] [:text :string]
                                            [:source {:optional true} [:enum "default" "rule" "model"]]]]]
   [:evidence {:optional true} [:vector [:map {:closed true} [:span :string] [:target :string]
                                         [:via :string] [:score {:optional true} number?]]]]
   [:confidence {:optional true} [:and number? [:>= 0] [:<= 1]]]])

(def ^:private validator (m/validator QueryPlan))
(def ^:private explainer (m/explainer QueryPlan))

(defn schema-errors
  "V1: 返回 [{:code \"plan.schema\" :path [...] :message \"...\"}], 通过时为空。"
  [plan]
  (if (validator plan)
    []
    (let [ex (explainer plan)
          humanized (me/humanize ex)]
      (vec (for [{:keys [in]} (:errors ex)]
             {:code "plan.schema"
              :path (vec in)
              :message (str (str/join "." (map #(if (keyword? %) (name %) (str %)) in)) ": "
                            (pr-str (get-in humanized in)))})))))

(defn plan-refs
  "计划中引用的全部语义对象 [[path ref] ...]。"
  [plan]
  (concat
   (map-indexed (fn [i m] [[:metrics i] (:ref m)]) (:metrics plan))
   (map-indexed (fn [i d] [[:dimensions i] (:ref d)]) (:dimensions plan))
   (map-indexed (fn [i f] [[:filters i] (:ref f)]) (:filters plan))
   (map-indexed (fn [i o] [[:order_by i] (:ref o)]) (:order_by plan))
   (when-let [td (get-in plan [:time :dimension])] [[[:time :dimension] td]])
   (when-let [d (:detail plan)]
     (cons [[:detail :entity] (:entity d)]
           (map-indexed (fn [i f] [[:detail :fields i] f]) (:fields d))))))

(defn ref-errors
  "V2: 引用必须存在于 Release 中。has-ref? 为 (fn [ref] bool)。"
  [plan has-ref?]
  (vec (for [[path ref] (plan-refs plan)
             :when (not (has-ref? ref))]
         {:code "plan.unknown_ref" :path path :message (str "未知对象 " ref)})))

(defn validate [plan has-ref?]
  (let [errs (schema-errors plan)]
    (if (seq errs) errs (ref-errors plan has-ref?))))
