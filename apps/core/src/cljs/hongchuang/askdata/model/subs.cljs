(ns hongchuang.askdata.model.subs
  (:require
   [hongchuang.askdata.model.form :as form]
   [re-frame.core :as rf]))

(rf/reg-sub ::model (fn [db _] (:model db)))
(rf/reg-sub ::route (fn [db _] (:route db)))
(rf/reg-sub ::editor :<- [::model] (fn [m _] (:editor m)))
(rf/reg-sub ::meta :<- [::model] (fn [m _] (:meta m)))
(rf/reg-sub ::changes :<- [::model] (fn [m _] (:changes m)))
(rf/reg-sub ::synonyms :<- [::model] (fn [m _] (:synonyms m)))
(rf/reg-sub ::publish :<- [::model] (fn [m _] (:publish m)))
(rf/reg-sub ::releases :<- [::model] (fn [m _] (:releases m)))
(rf/reg-sub ::diff :<- [::model] (fn [m _] (:diff m)))

(rf/reg-sub
 ::table-items
 :<- [::model]
 (fn [{:keys [items q synonyms show-deprecated?]} _]
   (let [shown (filter #(form/matches? q % (get synonyms (:ref %))) items)]
     {:items (->> shown
                  (remove #(and (not show-deprecated?) (= "deprecated" (:status %))))
                  (sort-by (juxt #(or (first (:tags %)) "~") :label))
                  vec)
      :deprecated-count (count (filter #(= "deprecated" (:status %)) items))
      :total (count (remove #(= "deprecated" (:status %)) items))})))

(rf/reg-sub
 ::active-release
 :<- [::releases]
 (fn [rs _] (some #(when (:active %) %) rs)))

(rf/reg-sub
 ::dirty?
 :<- [::editor]
 (fn [{:keys [original form]} _] (boolean (and original (form/dirty? original form)))))

(rf/reg-sub
 ::field-errors
 :<- [::editor]
 :<- [::meta]
 (fn [[{:keys [form]} meta] _]
   (when form (form/local-errors form (map :ref (:metrics meta))))))
