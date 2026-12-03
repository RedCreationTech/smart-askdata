(ns hongchuang.askdata.semantic.action-release-test
  (:require [clojure.test :refer [deftest is]]
            [hongchuang.askdata.ask :as ask]
            [hongchuang.askdata.pipeline :as pipeline]
            [hongchuang.askdata.semantic.release :as rel]
            [hongchuang.askdata.web.controllers.semantic :as controller]))

(deftest ontology-actions-follow-release-and-preview-permissions
  (let [active (atom 1)
        perms (atom #{"ask"})
        releases (reify rel/Releases
                   (active-id [_ _] @active)
                   (model-of [_ id] {:snapshot {:actions [{:ref "action.qc" :pipeline_id id}]}}))
        deps {:query-fn (fn [_ _] {:kind "action" :definition {:ref "action.qc" :pipeline_id 3}})
              :releases releases}
        req {:session {:identity {:id 1}} :path-params {:ref "action.qc"}}]
    (with-redefs [ask/load-user (fn [_ _] {:id 1 :permissions @perms})
                  pipeline/run-saved (fn [_ _ pipeline-id _] pipeline-id)]
      (is (= 1 (get-in (controller/execute-ontology-action deps req) [:body :result])))
      (is (= 403 (:status (controller/preview-ontology-action deps req))))
      (swap! perms conj "model.edit")
      (is (= 3 (get-in (controller/preview-ontology-action deps req) [:body :result])))
      (reset! active 2)
      (is (= 2 (get-in (controller/execute-ontology-action deps req) [:body :result])))
      (reset! active 1)
      (is (= 1 (get-in (controller/execute-ontology-action deps req) [:body :result]))))))
