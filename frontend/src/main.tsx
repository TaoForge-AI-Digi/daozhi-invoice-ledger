import React from 'react';
import ReactDOM from 'react-dom/client';
import { ConfigProvider } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import App from './App';

import './styles/variables.css';
import './styles/global.css';
import './styles/antd-overrides.css';

/**
 * 道至 design tokens mirrored into Ant Design.
 * Single light theme so every surface matches 道至's flat, 4px-radius
 * visual language.
 */
const SANS_STACK =
  "'Noto Sans SC', 'PingFang SC', 'Hiragino Sans GB', 'HarmonyOS Sans SC', 'Microsoft YaHei', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif";

const BRAND = '#6368F2';
const BRAND_HOVER = '#4F54E8';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ConfigProvider
      locale={zhCN}
      theme={{
        token: {
          colorPrimary: BRAND,
          colorLink: BRAND_HOVER,
          colorLinkHover: BRAND,
          colorBgBase: '#FFFFFF',
          colorBgLayout: '#F5F7FB',
          colorBgContainer: '#FFFFFF',
          colorBgElevated: '#FFFFFF',
          colorBorder: '#D8E0EA',
          colorBorderSecondary: '#E5EAF2',
          colorText: '#0F172A',
          colorTextSecondary: '#33475F',
          colorTextTertiary: '#64748B',
          colorTextPlaceholder: '#94A3B8',
          colorSuccess: '#16A34A',
          colorWarning: '#D97706',
          colorError: '#DC2626',
          colorInfo: BRAND,
          borderRadius: 4,
          borderRadiusLG: 4,
          borderRadiusSM: 2,
          fontFamily: SANS_STACK,
          fontSize: 14,
          controlHeight: 32,
          wireframe: false,
        },
        components: {
          Button: {
            primaryShadow: '0 3px 10px rgba(99, 104, 242, 0.22)',
            defaultShadow: 'none',
            dangerShadow: 'none',
            fontWeight: 500,
          },
          Table: {
            headerBg: '#F8FAFC',
            headerColor: '#64748B',
            headerSplitColor: 'transparent',
            rowHoverBg: '#F8FAFC',
            rowSelectedBg: '#EEF0FF',
            rowSelectedHoverBg: '#E6E9FF',
            borderColor: '#EEF2F8',
            cellPaddingBlock: 9,
            cellPaddingInline: 10,
            cellFontSize: 13,
          },
          Card: {
            borderRadiusLG: 4,
            paddingLG: 14,
          },
          Input: {
            activeShadow: '0 0 0 2px rgba(99, 104, 242, 0.14)',
            paddingBlock: 5,
          },
          Select: {
            optionSelectedBg: '#EEF0FF',
          },
          Modal: {
            borderRadiusLG: 4,
            headerBg: '#FFFFFF',
            contentBg: '#FFFFFF',
            titleFontSize: 16,
          },
          Drawer: {
            paddingLG: 16,
          },
          Menu: {
            itemHeight: 32,
            itemBorderRadius: 4,
          },
          Tabs: {
            inkBarColor: BRAND,
            itemSelectedColor: BRAND_HOVER,
            horizontalItemGutter: 18,
          },
          Pagination: {
            itemActiveBg: BRAND,
          },
          Tooltip: {
            colorBgSpotlight: '#111F34',
            borderRadius: 4,
          },
          Segmented: {
            itemSelectedBg: '#FFFFFF',
            trackBg: '#F1F5F9',
            borderRadius: 4,
          },
          Progress: {
            defaultColor: BRAND,
          },
          Switch: {
            colorPrimary: BRAND,
          },
        },
      }}
    >
      <App />
    </ConfigProvider>
  </React.StrictMode>
);
