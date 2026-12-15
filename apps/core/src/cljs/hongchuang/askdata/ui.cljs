(ns hongchuang.askdata.ui
  "Ant Design 组件与主题的集中引用 (06 §4)。页面里以 [:> ui/Button {...}] 形式使用;
  需要把 hiccup 传给 antd 的 ReactNode 属性时用 (ui/el [...])。"
  (:require
   ["@ant-design/icons" :as icons]
   ["antd" :as antd]
   ["antd/locale/zh_CN" :default zhCN]
   ["react" :as react]
   [reagent.core :as r]))

(def locale zhCN)

;; 主题: 沿用 08 原型的品牌蓝, 成功/警告/错误色用 antd 默认色板; 圆角 6。
(def theme
  {:token {:colorPrimary "#1F4FD8"
           :colorInfo "#1F4FD8"
           :colorLink "#1F4FD8"
           :borderRadius 6
           :fontFamily "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', 'Noto Sans SC', 'Helvetica Neue', Arial, sans-serif"
           :colorBgLayout "#F4F5F7"}
   :components {:Layout {:siderBg "#0F1B33" :triggerBg "#0B1428" :headerBg "#FFFFFF" :headerHeight 56 :headerPadding "0 24px"}
                :Menu {:darkItemBg "#0F1B33" :darkSubMenuItemBg "#0B1428" :darkItemSelectedBg "#1F4FD8"}
                :Card {:headerFontSize 15}
                :Table {:headerBg "#FAFAFB"}}})

(defn el [hiccup] (r/as-element hiccup))

;; ---------------------------------------------------------------- 组件
(def ConfigProvider antd/ConfigProvider)
(def App antd/App)
(def Layout antd/Layout)
(def Sider (.-Sider antd/Layout))
(def Header (.-Header antd/Layout))
(def Content (.-Content antd/Layout))
(def Menu antd/Menu)
(def Button antd/Button)
(def Card antd/Card)
(def Space antd/Space)
(def Flex antd/Flex)
(def Row antd/Row)
(def Col antd/Col)
(def Divider antd/Divider)
(def Typography antd/Typography)
(def Title (.-Title antd/Typography))
(def Text (.-Text antd/Typography))
(def Paragraph (.-Paragraph antd/Typography))
(def Link (.-Link antd/Typography))
(def Form antd/Form)
(def FormItem (.-Item antd/Form))
(def Input antd/Input)
(def TextArea (.-TextArea antd/Input))
(def Password (.-Password antd/Input))
(def Search (.-Search antd/Input))
(def InputNumber antd/InputNumber)
(def Select antd/Select)
(def Checkbox antd/Checkbox)
(def CheckboxGroup (.-Group antd/Checkbox))
(def Radio antd/Radio)
(def RadioGroup (.-Group antd/Radio))
(def RadioButton (.-Button antd/Radio))
(def Switch antd/Switch)
(def Segmented antd/Segmented)
(def Tag antd/Tag)
(def Badge antd/Badge)
(def Tooltip antd/Tooltip)
(def Popconfirm antd/Popconfirm)
(def Modal antd/Modal)
(def Drawer antd/Drawer)
(def Tabs antd/Tabs)
(def Table antd/Table)
(def Descriptions antd/Descriptions)
(def Alert antd/Alert)
(def Result antd/Result)
(def Blank antd/Empty)
(def Spin antd/Spin)
(def Steps antd/Steps)
(def Statistic antd/Statistic)
(def Timeline antd/Timeline)
(def Pagination antd/Pagination)
(def Collapse antd/Collapse)
(def Progress antd/Progress)
(def RangePicker (.-RangePicker antd/DatePicker))
(def Breadcrumb antd/Breadcrumb)
(def Dropdown antd/Dropdown)
(def Avatar antd/Avatar)
(def Skeleton antd/Skeleton)
(def Upload antd/Upload)
(def Dragger (.-Dragger antd/Upload))

(def message antd/message)

;; ---------------------------------------------------------------- 图标
(def icon
  {:ask icons/MessageOutlined
   :metric icons/BarChartOutlined
   :graph icons/ApartmentOutlined
   :cluster icons/ClusterOutlined
   :release icons/BranchesOutlined
   :plus icons/PlusOutlined
   :send icons/SendOutlined
   :mic icons/AudioOutlined
   :stop icons/StopOutlined
   :user icons/UserOutlined
   :lock icons/LockOutlined
   :logout icons/LogoutOutlined
   :like icons/LikeOutlined
   :like-on icons/LikeFilled
   :dislike icons/DislikeOutlined
   :dislike-on icons/DislikeFilled
   :code icons/CodeOutlined
   :info icons/InfoCircleOutlined
   :question icons/QuestionCircleOutlined
   :search icons/SearchOutlined
   :back icons/ArrowLeftOutlined
   :save icons/SaveOutlined
   :delete icons/DeleteOutlined
   :undo icons/UndoOutlined
   :play icons/CaretRightOutlined
   :check icons/CheckCircleOutlined
   :database icons/DatabaseOutlined
   :history icons/HistoryOutlined
   :swap icons/SwapOutlined
   :rocket icons/CloudUploadOutlined
   :reload icons/ReloadOutlined
   :tag icons/TagsOutlined
   :chat icons/CommentOutlined
   :source icons/DatabaseOutlined
   :dataset icons/TableOutlined
   :build icons/BuildOutlined
   :edit icons/EditOutlined
   :link icons/LinkOutlined
   :upload icons/UploadOutlined
   :download icons/DownloadOutlined
   :term icons/TranslationOutlined
   :audit icons/AuditOutlined
   :team icons/TeamOutlined
   :safety icons/SafetyOutlined
   :experiment icons/ExperimentOutlined
   :fund icons/FundOutlined
   :book icons/ReadOutlined
   :inbox icons/InboxOutlined
   :eye icons/EyeOutlined
   :bulb icons/BulbOutlined
   :warning icons/ExclamationCircleOutlined
   :flow icons/NodeIndexOutlined
   :api icons/ApiOutlined
   :copy icons/CopyOutlined
   :file icons/FileTextOutlined   :file-pdf icons/FilePdfOutlined
   :file-word icons/FileWordOutlined
   :file-excel icons/FileExcelOutlined
   :file-ppt icons/FilePptOutlined
   :file-md icons/FileMarkdownOutlined})

(defn i
  "装饰性图标元素: (ui/i :plus)。默认 aria-hidden, 不计入按钮的可访问名称。"
  [k & [props]]
  (r/create-element (icon k) (clj->js (merge {:aria-hidden true} props))))

(defonce ^:private app-notification (atom nil))

(defn capture-app
  "获取 App 的通知实例, 让提示继承主题与语言。"
  []
  (let [app (.useApp antd/App)]
    (reset! app-notification (.-notification app)))
  nil)

(defn notify! [kind options]
  (let [n (or @app-notification antd/notification)
        options (merge {:duration 3 :placement "topRight"
                        :key (str (name kind) ":" (:message options))} options)]
    (.call (aget n (name kind)) n (clj->js options))))

(defn toast!
  ([text] (toast! :success text))
  ([kind text] (notify! kind {:message text})))

(defn TransientAlert [props]
  (let [kind (or (.-type props) "info")
        title (.-title props)
        description (.-description props)]
    (react/useEffect
     (fn []
       (notify! (keyword kind) {:message title :description description})
       js/undefined)
     #js [kind title description])
    nil))
