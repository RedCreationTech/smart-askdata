(ns hongchuang.askdata.web.routes.api
  (:require
    [hongchuang.askdata.web.controllers.askdata :as c]
    [hongchuang.askdata.web.controllers.datasource :as dsc]
    [hongchuang.askdata.web.controllers.federation :as fedc]
    [hongchuang.askdata.web.controllers.graphmine :as gmc]
    [hongchuang.askdata.web.controllers.health :as health]
    [hongchuang.askdata.web.controllers.internal :as ic]
    [hongchuang.askdata.web.controllers.semantic :as sm]
    [hongchuang.askdata.web.controllers.eval :as evc]
    [hongchuang.askdata.web.controllers.admin :as adc]
    [hongchuang.askdata.web.controllers.kb :as kbc]
    [hongchuang.askdata.web.controllers.pipeline :as plc]
    [hongchuang.askdata.web.middleware.auth :as auth]
    [hongchuang.askdata.web.middleware.exception :as exception]
    [hongchuang.askdata.web.middleware.formats :as formats]
    [integrant.core :as ig]
    [reitit.coercion.malli :as malli]
    [reitit.ring.coercion :as coercion]
    [reitit.ring.middleware.muuntaja :as muuntaja]
    [reitit.ring.middleware.parameters :as parameters]
    [reitit.swagger :as swagger]))

(def route-data
  {:coercion   malli/coercion
   :muuntaja   formats/instance
   :swagger    {:id ::api}
   :middleware [;; query-params & form-params
                parameters/parameters-middleware
                  ;; content-negotiation
                muuntaja/format-negotiate-middleware
                  ;; encoding response body
                muuntaja/format-response-middleware
                  ;; exception handling
                coercion/coerce-exceptions-middleware
                  ;; decoding request body
                muuntaja/format-request-middleware
                  ;; coercing response bodys
                coercion/coerce-response-middleware
                  ;; coercing request parameters
                coercion/coerce-request-middleware
                  ;; exception handling
                exception/wrap-exception
                  ;; session 身份 (buddy)
                auth/wrap-auth]})

;; Routes
(def Ask [:map [:question :string]])
(def DatasourceIn [:map [:code :string] [:name :string] [:type :string] [:conn [:map-of :keyword :any]]
                   [:password {:optional true} [:maybe :string]]
                   [:max_rows {:optional true} [:maybe :int]] [:timeout_ms {:optional true} [:maybe :int]]])
(def DatasourcePatch [:map [:name {:optional true} [:maybe :string]] [:conn {:optional true} [:maybe [:map-of :keyword :any]]]
                      [:password {:optional true} [:maybe :string]]
                      [:max_rows {:optional true} [:maybe :int]] [:timeout_ms {:optional true} [:maybe :int]]])
(def Patch [:map [:plan_patch [:map-of :keyword :any]]])
(def AnyMap [:map-of :keyword :any])
(def Feedback [:map [:rating [:enum -1 1]] [:reasons {:optional true} [:vector :string]]
               [:comment {:optional true} [:maybe :string]]])
(def ParseInput [:map [:text {:optional true} [:maybe :string]]
                      [:file_name {:optional true} [:maybe :string]]
                      [:content_base64 {:optional true} [:maybe :string]]
                      [:limit {:optional true} [:maybe :int]]])
(def ParseCodegen [:map [:text {:optional true} [:maybe :string]]
                       [:file_name {:optional true} [:maybe :string]]
                       [:content_base64 {:optional true} [:maybe :string]]
                       [:limit {:optional true} [:maybe :int]]
                       [:instruction {:optional true} [:maybe :string]]
                       [:columns {:optional true} [:maybe [:vector :string]]]
                       [:max_attempts {:optional true} [:maybe :int]]
                       [:timeout_ms {:optional true} [:maybe :int]]])
(def ParseRun [:map [:text {:optional true} [:maybe :string]]
                    [:file_name {:optional true} [:maybe :string]]
                    [:content_base64 {:optional true} [:maybe :string]]
                    [:limit {:optional true} [:maybe :int]]
                    [:code :string] [:timeout_ms {:optional true} [:maybe :int]]])
(def ParseExport [:map [:text {:optional true} [:maybe :string]]
                       [:file_name {:optional true} [:maybe :string]]
                       [:content_base64 {:optional true} [:maybe :string]]
                       [:code {:optional true} [:maybe :string]]
                       [:detected_format {:optional true} [:maybe :string]]
                       [:output_format [:enum "csv" "json"]]
                       [:timeout_ms {:optional true} [:maybe :int]]])
(def ParseLoad [:map [:table :string] [:schema_name {:optional true} [:maybe :string]]
                      [:columns {:optional true} [:maybe [:vector :string]]]
                      [:rows {:optional true} [:maybe [:vector [:vector :any]]]]
                      [:text {:optional true} [:maybe :string]]
                      [:file_name {:optional true} [:maybe :string]]
                      [:content_base64 {:optional true} [:maybe :string]]
                      [:code {:optional true} [:maybe :string]]
                      [:detected_format {:optional true} [:maybe :string]]
                      [:timeout_ms {:optional true} [:maybe :int]]
                      [:create {:optional true} [:maybe :boolean]]])
(def FederationIn [:map
                   [:code :string] [:name :string]
                   [:description {:optional true} [:maybe :string]]
                   [:sql :string] [:sources [:vector :string]]
                   [:max_rows {:optional true} [:maybe :int]]
                   [:timeout_ms {:optional true} [:maybe :int]]
                   [:status {:optional true} [:maybe [:enum "active" "disabled"]]]])
(def FederationPatch [:map
                      [:code {:optional true} [:maybe :string]]
                      [:name {:optional true} [:maybe :string]]
                      [:description {:optional true} [:maybe :string]]
                      [:sql {:optional true} [:maybe :string]]
                      [:sources {:optional true} [:maybe [:vector :string]]]
                      [:max_rows {:optional true} [:maybe :int]]
                      [:timeout_ms {:optional true} [:maybe :int]]
                      [:status {:optional true} [:maybe [:enum "active" "disabled"]]]])
(def FederationValidate [:map [:sql :string] [:sources [:vector :string]]])
(def FederationQuery [:map
                      [:sql :string] [:sources [:vector :string]]
                      [:params {:optional true} [:maybe AnyMap]]
                      [:limit {:optional true} [:maybe :int]]
                      [:timeout_ms {:optional true} [:maybe :int]]])
(def FederationViewQuery [:map
                          [:params {:optional true} [:maybe AnyMap]]
                          [:limit {:optional true} [:maybe :int]]])
(def WizardColumn [:map [:name :string] [:agg {:optional true} [:maybe :string]]])
(def WizardEntity [:map
                   [:source :string]
                   [:schema {:optional true} [:maybe :string]]
                   [:table :string]
                   [:columns {:optional true} [:maybe [:vector WizardColumn]]]])
(def WizardSide [:map [:entity :int] [:column :string]])
(def WizardJoin [:map
                 [:type {:optional true} [:maybe :string]]
                 [:left WizardSide] [:right WizardSide]])
(def WizardFilter [:map
                    [:entity :int] [:column :string] [:op :string]
                    [:value {:optional true} [:maybe :string]]])
(def FederationGenerate [:map
                           [:mode {:optional true} [:maybe :string]]
                           [:entities [:vector WizardEntity]]
                           [:joins {:optional true} [:maybe [:vector WizardJoin]]]
                           [:filters {:optional true} [:maybe [:vector WizardFilter]]]
                           [:aggregates {:optional true} [:maybe :boolean]]])

(def GraphOverview [:map [:datasource :string]])
(def GraphSearch [:map
                  [:datasource :string]
                  [:label {:optional true} [:maybe :string]]
                  [:keyword {:optional true} [:maybe :string]]
                  [:limit {:optional true} [:maybe :int]]])
(def GraphNeighbors [:map
                     [:rel_type {:optional true} :string]
                     [:datasource :string]
                     [:node_id :string]
                     [:depth {:optional true} [:maybe :int]]
                     [:limit {:optional true} [:maybe :int]]])
(def GraphPath [:map
                [:datasource :string]
                [:from_id :string]
                [:to_id :string]
                [:max_depth {:optional true} [:maybe :int]]])
(def GraphAllPaths [:map
                    [:datasource :string]
                    [:from_id :string]
                    [:to_id :string]
                    [:max_depth {:optional true} [:maybe :int]]
                    [:max_paths {:optional true} [:maybe :int]]])
(def GraphPatterns [:map
                    [:datasource :string]
                    [:limit {:optional true} [:maybe :int]]])
(def GraphWriteback [:map
                     [:datasource :string]
                     [:patterns [:vector AnyMap]]
                     [:confirm {:optional true} [:maybe :boolean]]])
(def GraphCommunities [:map                       [:datasource :string]
                       [:label {:optional true} [:maybe :string]]
                       [:limit {:optional true} [:maybe :int]]
                       [:min_size {:optional true} [:maybe :int]]])
(def GraphCypher [:map
                  [:datasource :string]
                  [:cypher :string]
                  [:params {:optional true} [:maybe AnyMap]]
                  [:limit {:optional true} [:maybe :int]]])
(def GraphOntologyWriteback [:map
                     [:rel_type {:optional true} [:maybe :string]]
                     [:datasource :string]
                     [:mode {:optional true} [:enum "neighbors" "shortest_path" "communities"]]
                     [:node_id {:optional true} [:maybe :string]]
                     [:from_id {:optional true} [:maybe :string]]
                     [:to_id {:optional true} [:maybe :string]]
                     [:depth {:optional true} [:maybe :int]]
                     [:max_depth {:optional true} [:maybe :int]]
                     [:label {:optional true} [:maybe :string]]
                     [:min_size {:optional true} [:maybe :int]]
                     [:limit {:optional true} [:maybe :int]]])

;; 编排与数据 API (M6)
(def PipelineIn [:map
                 [:code :string] [:name :string]
                 [:description {:optional true} [:maybe :string]]
                 [:graph AnyMap]
                 [:status {:optional true} [:maybe [:enum "draft" "active" "disabled"]]]])
(def PipelinePatch [:map
                    [:code {:optional true} [:maybe :string]]
                    [:name {:optional true} [:maybe :string]]
                    [:description {:optional true} [:maybe :string]]
                    [:graph {:optional true} [:maybe AnyMap]]
                    [:status {:optional true} [:maybe [:enum "draft" "active" "disabled"]]]])
(def PipelinePreview [:map
                      [:graph AnyMap]
                      [:params {:optional true} [:maybe AnyMap]]
                      [:limit {:optional true} [:maybe :int]]])
(def PipelineRun [:map
                  [:params {:optional true} [:maybe AnyMap]]
                  [:limit {:optional true} [:maybe :int]]])
(def PublishIn [:map
                [:slug {:optional true} [:maybe :string]]
                [:name {:optional true} [:maybe :string]]
                [:description {:optional true} [:maybe :string]]
                [:max_rows {:optional true} [:maybe :int]]
                [:timeout_ms {:optional true} [:maybe :int]]
                [:method {:optional true} [:maybe :string]]])

(defn api-routes [opts]
  (let [h (fn [f] (fn [req] (f opts req)))]
    [["/swagger.json"
      {:get {:no-doc  true
             :swagger {:info {:title "红创智能问数 Core API"}}
             :handler (swagger/create-swagger-handler)}}]
     ["/health"
      ;; note that use of the var is necessary
      ;; for reitit to reload routes without
      ;; restarting the system
      {:get #'health/healthcheck!}]
     ["/v1"
      ["/auth/login" {:post {:parameters {:body [:map [:username :string] [:password :string]]}
                             :handler (h #'c/login)}}]
      ["/auth/logout" {:post {:handler (h #'c/logout)}}]
      ["/me" {:get {:handler (h #'c/me)}}]
      ["/conversations" {:get  {:handler (h #'c/list-conversations)}
                         :post {:parameters {:body [:map [:title {:optional true} [:maybe :string]]]}
                                :handler (h #'c/create-conversation)}}]
      ["/conversations/:id/runs" {:get {:handler (h #'c/conversation-runs)}}]
      ["/conversations/:id/ask" {:post {:parameters {:body Ask} :handler (h #'c/ask)}}]
      ["/runs/:id" {:get {:handler (h #'c/get-run)}}]
      ["/runs/:id/rerun" {:post {:parameters {:body Patch} :handler (h #'c/rerun)}}]
      ["/runs/:id/feedback" {:post {:parameters {:body Feedback} :handler (h #'c/feedback)}}]
      ["/releases" {:get {:handler (h #'c/list-releases)}
                    :post {:parameters {:body [:map [:version_label {:optional true} [:maybe :string]]
                                               [:notes {:optional true} [:maybe :string]]
                                               [:activate {:optional true} :boolean]]}
                           :handler (h #'sm/publish)}}]
      ["/releases/:id/activate" {:post {:handler (h #'sm/activate)}}]
      ["/releases/:id/diff" {:get {:handler (h #'sm/release-diff)}}]
      ["/semantic/objects" {:get {:handler (h #'sm/list-objects)}
                            :post {:parameters {:body [:map [:kind :string] [:definition AnyMap]]}
                                   :handler (h #'sm/create-object)}}]
      ["/semantic/objects/:ref" {:get {:handler (h #'sm/get-object)}
                                 :put {:parameters {:body [:map [:definition AnyMap] [:revision :int]
                                                           [:note {:optional true} [:maybe :string]]]}
                                       :handler (h #'sm/update-object)}}]
      ["/semantic/objects/:ref/deprecate" {:post {:parameters {:body [:map [:revision :int]]}
                                                  :handler (h #'sm/deprecate-object)}}]
      ["/semantic/meta" {:get {:handler (h #'sm/meta-info)}}]
      ["/semantic/terms" {:get {:handler (h #'sm/list-terms)}
                          :post {:parameters {:body [:map [:text :string]
                                                     [:kind [:enum "synonym" "value_alias" "ambiguous"]]
                                                     [:target :any]]}
                                 :handler (h #'sm/create-term)}}]
      ["/semantic/terms/:id" {:put {:parameters {:body [:map [:text :string] [:kind :string] [:target :any]]}
                                    :handler (h #'sm/update-term)}
                              :delete {:handler (h #'sm/delete-term)}}]
      ["/semantic/terms-review" {:post {:parameters {:body [:map [:ids [:vector {:min 1 :max 500} :int]]
                                                            [:status [:enum "approved" "rejected"]]]}
                                        :handler (h #'sm/review-terms)}}]
      ["/semantic/terms-import" {:post {:parameters {:body [:map [:csv [:string {:max 1000000}]]
                                                            [:dry_run {:optional true} :boolean]]}
                                        :handler (h #'sm/import-terms)}}]
      ["/semantic/terms-export" {:get {:handler (h #'sm/export-terms)}}]
      ["/semantic/link-test" {:post {:parameters {:body [:map [:question [:string {:min 1 :max 200}]]
                                                         [:source {:optional true} [:enum "workspace" "release"]]]}
                                     :handler (h #'sm/link-test)}}]
      ["/semantic/changes" {:get {:handler (h #'sm/changes)}}]
      ["/semantic/graph" {:get {:handler (h #'sm/knowledge-graph)}}]
      ["/semantic/ontology" {:get {:handler (h #'sm/ontology-view)}}]
      ["/semantic/ontology/bootstrap" {:post {:handler (h #'sm/ontology-bootstrap)}}]
      ["/semantic/ontology/evolution" {:post {:parameters {:body [:map [:changes AnyMap]
                                                                         [:impacts {:optional true} [:vector AnyMap]]]}
                                                :handler (h #'sm/ontology-evolution)}}]
      ["/semantic/ontology/actions/:ref/execute"
       {:post {:parameters {:body [:map
                                  [:params {:optional true} [:maybe AnyMap]]
                                  [:limit {:optional true} [:maybe :int]]]}
               :handler (h #'sm/execute-ontology-action)}}]
      ["/semantic/ontology/actions/:ref/preview"
       {:post {:parameters {:body [:map
                                  [:params {:optional true} [:maybe AnyMap]]
                                  [:limit {:optional true} [:maybe :int]]]}
               :handler (h #'sm/preview-ontology-action)}}]
      ["/semantic/structure" {:get {:handler (h #'sm/structure)}}]
      ["/admin/users" {:get {:handler (h #'adc/users)}
                       :post {:parameters {:body AnyMap} :handler (h #'adc/save-user)}}]
      ["/admin/users/:id" {:put {:parameters {:body AnyMap} :handler (h #'adc/save-user)}}]
      ["/admin/roles" {:post {:parameters {:body AnyMap} :handler (h #'adc/save-role)}}]
      ["/admin/roles/:id" {:put {:parameters {:body AnyMap} :handler (h #'adc/save-role)}}]
      ["/admin/policies" {:get {:handler (h #'adc/policies)}}]
      ["/admin/policies/row" {:post {:parameters {:body AnyMap} :handler (h #'adc/save-row-policy)}}]
      ["/admin/policies/row/:id" {:put {:parameters {:body AnyMap} :handler (h #'adc/save-row-policy)}
                                  :delete {:handler (h #'adc/delete-row-policy)}}]
      ["/admin/policies/column" {:post {:parameters {:body [:map [:role_id {:optional true} [:maybe :int]] [:dim_ref :string]
                                                            [:mode [:enum "allow" "mask" "deny"]]]}
                                        :handler (h #'adc/save-column-policy)}}]
      ["/admin/policies/column/:id" {:put {:parameters {:body [:map [:role_id {:optional true} [:maybe :int]] [:dim_ref :string]
                                                                [:mode [:enum "allow" "mask" "deny"]]]}
                                           :handler (h #'adc/save-column-policy)}
                                     :delete {:handler (h #'adc/delete-column-policy)}}]
      ["/admin/grants/metric" {:post {:parameters {:body [:map [:role :string] [:selector :string]
                                                          [:effect {:optional true} [:enum "allow" "deny"]]]}
                                      :handler (h #'adc/add-metric-grant)}}]
      ["/admin/grants/metric/:id" {:delete {:handler (h #'adc/delete-metric-grant)}}]
      ["/admin/grants/datasource" {:post {:parameters {:body [:map [:role :string] [:datasource :string] [:granted :boolean]]}
                                          :handler (h #'adc/set-datasource-grant)}}]
      ["/admin/policies/simulate" {:post {:parameters {:body [:map [:user_id :int] [:question [:string {:min 1 :max 200}]]]}
                                          :handler (h #'adc/simulate)}}]
      ["/admin/audit" {:get {:handler (h #'adc/audit)}}]
      ["/admin/runs" {:get {:handler (h #'adc/problem-runs)}}]
      ["/admin/runs/:id" {:get {:handler (h #'adc/run-trace)}}]
      ["/admin/runs/:id/review" {:post {:parameters {:body [:map [:status :string]]} :handler (h #'adc/review-feedback)}}]
      ["/admin/cases-from-run" {:post {:parameters {:body [:map [:run_id :string] [:code :string] [:expect_intent :string]
                                                           [:expect_metrics {:optional true} [:vector :string]]
                                                           [:title {:optional true} [:maybe :string]]]}
                                       :handler (h #'adc/case-from-run)}}]
      ["/eval/cases" {:get {:handler (h #'evc/list-cases)}}]
      ["/eval/cases-import" {:post {:parameters {:body [:map [:yaml {:optional true} [:string {:max 2000000}]]
                                                        [:demo {:optional true} :boolean]]}
                                    :handler (h #'evc/import-cases)}}]
      ["/eval/cases/:id" {:patch {:parameters {:body [:map [:enabled :boolean]]} :handler (h #'evc/update-case)}
                          :delete {:handler (h #'evc/delete-case)}}]
      ["/eval/runs" {:get {:handler (h #'evc/list-runs)}
                     :post {:parameters {:body [:map [:release_id {:optional true} [:maybe :int]]
                                                [:case_codes {:optional true} [:vector :string]]
                                                [:tags {:optional true} [:vector :string]]
                                                [:notes {:optional true} [:maybe :string]]]}
                            :handler (h #'evc/start-run)}}]
      ["/eval/runs/:id" {:get {:handler (h #'evc/get-run)}}]
      ["/semantic/bootstrap" {:post {:parameters {:body [:map [:datasource_id :int] [:table_ids [:vector {:min 1 :max 50} :int]]]}
                                     :handler (h #'sm/bootstrap-drafts)}}]
      ["/semantic/labels-suggest" {:post {:parameters {:body [:map [:refs {:optional true} [:vector {:max 2000} :string]]]}
                                          :handler (h #'sm/labels-suggest)}}]
      ["/semantic/labels-apply" {:post {:parameters {:body [:map [:items [:vector {:min 1 :max 2000}
                                                                            [:map [:ref :string] [:label :string]]]]]}
                                        :handler (h #'sm/labels-apply)}}]
      ["/semantic/validate" {:post {:handler (h #'sm/validate)}}]
      ["/semantic/preview" {:post {:parameters {:body [:map [:metric AnyMap]
                                                       [:dimension {:optional true} [:maybe :string]]
                                                       [:time {:optional true} [:maybe :string]]
                                                       [:grain {:optional true} [:maybe :string]]]}
                                   :handler (h #'sm/preview)}}]
      ["/catalog" {:get {:handler (h #'c/catalog)}}]
      ;; 知识库 (05 §2.10)
      ["/kb/documents" {:get {:handler (h #'kbc/list-documents)}
                        :post {:parameters {:body [:map [:file_name [:string {:min 1 :max 200}]]
                                                   [:content_base64 [:string {:max 30000000}]]
                                                   [:title {:optional true} [:maybe :string]]
                                                   [:roles {:optional true} [:maybe [:vector :string]]]
                                                   [:tags {:optional true} [:maybe [:vector :string]]]]}
                               :handler (h #'kbc/upload)}}]
      ["/kb/documents/:id" {:get {:handler (h #'kbc/get-document)}
                            :put {:parameters {:body [:map [:title {:optional true} [:maybe :string]]
                                                      [:roles {:optional true} [:maybe [:vector :string]]]
                                                      [:tags {:optional true} [:maybe [:vector :string]]]]}
                                  :handler (h #'kbc/update-document)}
                            :delete {:handler (h #'kbc/delete-document)}}]
      ["/kb/documents/:id/reprocess" {:post {:handler (h #'kbc/reprocess)}}]
      ["/kb/documents/:id/chunks" {:get {:handler (h #'kbc/chunks)}}]
      ["/kb/documents/:id/file" {:get {:handler (h #'kbc/download)}}]
      ["/kb/search" {:post {:parameters {:body [:map [:query [:string {:min 1 :max 200}]]
                                                [:document_ids {:optional true} [:maybe [:vector :int]]]
                                                [:k {:optional true} [:maybe [:int {:min 1 :max 20}]]]]}
                            :handler (h #'kbc/search)}}]
      ["/kb/suggestions" {:post {:parameters {:body [:map [:document_ids [:vector {:min 1 :max 50} :int]]]}
                                 :handler (h #'kbc/suggestions)}}]
      ["/kb/suggestions/apply" {:post {:parameters {:body [:map [:items [:vector {:min 1 :max 500} AnyMap]]]}
                                       :handler (h #'kbc/apply-suggestions)}}]
      ;; 跨源逻辑视图 (智治引擎 M4, 指标4)
      ["/federation/views" {:get {:handler (h #'fedc/list-views)}
                            :post {:parameters {:body FederationIn} :handler (h #'fedc/create-view)}}]
      ["/federation/views/:id" {:get {:handler (h #'fedc/get-view)}
                                :patch {:parameters {:body FederationPatch} :handler (h #'fedc/update-view)}
                                :delete {:handler (h #'fedc/delete-view)}}]
      ["/federation/views/:id/query" {:post {:parameters {:body FederationViewQuery} :handler (h #'fedc/query-view)}}]
      ["/federation/views/:id/publish" {:post {:parameters {:body PublishIn} :handler (h #'fedc/publish-view)}}]
      ["/federation/catalog" {:get {:handler (h #'fedc/catalog)}}]
      ["/federation/generate" {:post {:parameters {:body FederationGenerate} :handler (h #'fedc/generate)}}]
      ["/federation/validate" {:post {:parameters {:body FederationValidate} :handler (h #'fedc/validate-sql)}}]
      ["/federation/preview" {:post {:parameters {:body FederationQuery} :handler (h #'fedc/preview)}}]
      ;; 图关系挖掘 (智治引擎 M5, 指标5)
      ["/graphmine/datasources" {:get {:handler (h #'gmc/datasources)}}]
      ["/graphmine/overview" {:post {:parameters {:body GraphOverview} :handler (h #'gmc/overview)}}]
      ["/graphmine/search" {:post {:parameters {:body GraphSearch} :handler (h #'gmc/search)}}]
      ["/graphmine/neighbors" {:post {:parameters {:body GraphNeighbors} :handler (h #'gmc/neighbors)}}]
      ["/graphmine/shortest-path" {:post {:parameters {:body GraphPath} :handler (h #'gmc/shortest-path)}}]
      ["/graphmine/all-paths" {:post {:parameters {:body GraphAllPaths} :handler (h #'gmc/all-paths)}}]
      ["/graphmine/patterns" {:post {:parameters {:body GraphPatterns} :handler (h #'gmc/patterns)}}]
      ["/graphmine/writeback" {:post {:parameters {:body GraphWriteback} :handler (h #'gmc/writeback)}}]
      ["/graphmine/communities" {:post {:parameters {:body GraphCommunities} :handler (h #'gmc/communities)}}]      ["/graphmine/cypher" {:post {:parameters {:body GraphCypher} :handler (h #'gmc/run-cypher)}}]
      ["/graphmine/ontology-draft" {:post {:parameters {:body GraphOntologyWriteback} :handler (h #'gmc/ontology-writeback)}}]
      ;; 数据源 (05 §2.4)
      ["/datasources" {:get {:handler (h #'dsc/list-datasources)}
                       :post {:parameters {:body DatasourceIn} :handler (h #'dsc/create-datasource)}}]
      ["/datasource-tests" {:post {:parameters {:body [:map [:type :string] [:conn AnyMap]
                                                        [:password {:optional true} [:maybe :string]]]}
                                   :handler (h #'dsc/test-connection-config)}}]
      ["/datasources/:id" {:get {:handler (h #'dsc/get-datasource)}
                           :patch {:parameters {:body DatasourcePatch} :handler (h #'dsc/update-datasource)}
                           :delete {:handler (h #'dsc/delete-datasource)}}]
      ["/datasources/:id/test" {:post {:handler (h #'dsc/test-datasource)}}]
      ["/datasources/:id/introspect" {:post {:handler (h #'dsc/introspect)}}]
      ["/datasources/:id/scans" {:get {:handler (h #'dsc/scans)}}]
      ["/datasources/:id/scans/:scan-id" {:get {:handler (h #'dsc/scan)}}]
      ["/datasources/:id/tables" {:get {:handler (h #'dsc/tables)}}]
      ["/datasources/:id/parse/load" {:post {:parameters {:body ParseLoad} :handler (h #'dsc/parse-load)}}]
      ;; 多模态解析 (06 §5, 指标 2): 识别 / 生成代码 / 沙箱运行 不绑定数据源
      ["/parse/documents/:id/excerpt" {:get {:handler (h #'dsc/parse-excerpt)}}]
      ["/parse/documents/:id/original" {:get {:handler (h #'dsc/parse-original)}}]
      ["/parse/detect" {:post {:parameters {:body ParseInput} :handler (h #'dsc/parse-detect)}}]
      ["/parse/codegen" {:post {:parameters {:body ParseCodegen} :handler (h #'dsc/parse-codegen)}}]
      ["/parse/run" {:post {:parameters {:body ParseRun} :handler (h #'dsc/parse-run)}}]
      ["/parse/export" {:post {:parameters {:body ParseExport} :handler (h #'dsc/parse-export)}}]
      ["/tables/:id" {:get {:handler (h #'dsc/table)}}]
      ["/tables/:id/sample" {:get {:handler (h #'dsc/sample)}}]
      ["/tables/:id/profile" {:post {:handler (h #'dsc/profile)}}]
      ;; 智能建表 (06 §4)
      ["/datasources/:id/ddl/draft"
       {:post {:parameters {:body [:map
                                  [:intent {:optional true} [:maybe :string]]
                                  [:sample {:optional true} [:maybe AnyMap]]
                                  [:table {:optional true} [:maybe :string]]
                                  [:schema_name {:optional true} [:maybe :string]]]}
               :handler (h #'dsc/ddl-draft)}}]
      ["/datasources/:id/ddl/apply"
       {:post {:parameters {:body [:map
                                  [:ir AnyMap]
                                  [:dry_run {:optional true} [:maybe :boolean]]
                                  [:confirm {:optional true} [:maybe :boolean]]]}
               :handler (h #'dsc/ddl-apply)}}]
      ;; 编排与数据 API (智治引擎 M6, 指标6)
      ["/pipelines" {:get {:handler (h #'plc/list-pipelines)}
                     :post {:parameters {:body PipelineIn} :handler (h #'plc/create-pipeline)}}]
      ["/pipelines/:id" {:get {:handler (h #'plc/get-pipeline)}
                         :patch {:parameters {:body PipelinePatch} :handler (h #'plc/update-pipeline)}
                         :delete {:handler (h #'plc/delete-pipeline)}}]
      ["/pipelines/:id/preview" {:post {:parameters {:body PipelinePreview} :handler (h #'plc/preview)}}]
      ["/pipelines/:id/run" {:post {:parameters {:body PipelineRun} :handler (h #'plc/run-saved)}}]
      ["/pipelines/:id/schedule" {:get {:handler (h #'plc/get-schedule)}
                                   :put {:parameters {:body [:map
                                                            [:interval_minutes :int]
                                                            [:params {:optional true} [:maybe AnyMap]]
                                                            [:enabled {:optional true} [:maybe :boolean]]]}
                                         :handler (h #'plc/save-schedule)}
                                   :delete {:handler (h #'plc/delete-schedule)}}]
      ["/pipelines/:id/publish" {:post {:parameters {:body PublishIn} :handler (h #'plc/publish)}}]
      ["/assets/lineage/:kind/:id" {:get {:handler (h #'plc/lineage-detail)}}]
      ["/assets/lineage/:kind/:id/records" {:post {:parameters {:body [:map [:step :string] [:revision :int]
                                                                             [:params {:optional true} AnyMap]]}
                                                 :handler (h #'plc/lineage-records)}}]
      ["/assets" {:get {:handler (h #'plc/assets)}}]
      ["/published/:slug/docs" {:get {:handler (h #'plc/account-docs)}}]
      ["/published/:slug/call" {:get {:handler (h #'plc/account-api)}
                                :post {:parameters {:body [:maybe AnyMap]} :handler (h #'plc/account-api)}}]
      ["/data-apis" {:get {:handler (h #'plc/list-apis)}}]
      ["/data-apis/:id" {:get {:handler (h #'plc/get-api)}
                         :patch {:parameters {:body [:map [:status [:enum "published" "disabled"]]]}
                                 :handler (h #'plc/set-api-status)}}]
      ["/data-apis/:id/token" {:post {:handler (h #'plc/rotate-token)}}]]
     ;; AI Plane → Core 内部通道 (达梦 JDBC 代理): 令牌 + 来源地址校验, 不进 swagger 文档
     ["/internal/v1/dm" {:no-doc true}
      ["/open" {:post {:parameters {:body AnyMap} :handler (h #'ic/open)}}]
      ["/query" {:post {:parameters {:body AnyMap} :handler (h #'ic/query)}}]
      ["/foreign-keys" {:post {:parameters {:body AnyMap} :handler (h #'ic/foreign-keys)}}]
      ["/execute" {:post {:parameters {:body AnyMap} :handler (h #'ic/execute)}}]
      ["/commit" {:post {:parameters {:body AnyMap} :handler (h #'ic/commit)}}]
      ["/rollback" {:post {:parameters {:body AnyMap} :handler (h #'ic/rollback)}}]
      ["/close" {:post {:parameters {:body AnyMap} :handler (h #'ic/close)}}]]
     ;; 对外数据 API: Bearer 令牌鉴权, 不带会话
     ["/open/v1/:slug" {:get {:handler (h #'plc/open-api)}
                        :post {:parameters {:body [:maybe AnyMap]} :handler (h #'plc/open-api)}}]
     ["/open/docs" {:get {:handler (h #'plc/open-docs)}}]
     ["/open/openapi.json" {:get {:handler (h #'plc/open-openapi)}}]]))

(derive :reitit.routes/api :reitit/routes)

(defmethod ig/init-key :reitit.routes/api
  [_ {:keys [base-path]
      :or   {base-path ""}
      :as   opts}]
  (fn [] [base-path (update route-data :middleware conj (auth/wrap-hc-sso opts)) (api-routes opts)]))
