import { createContext, useContext } from 'react'

export interface FrameState {
  interactive: boolean
  near: boolean
  visible: boolean
  viewKey: string
}
export const FrameContext = createContext<FrameState>({ interactive: false, near: true, visible: true, viewKey: '' })
export const useInteractive = () => useContext(FrameContext).interactive
export const useVisible = () => useContext(FrameContext).visible
export const useNear = () => useContext(FrameContext).near
export const useViewKey = () => useContext(FrameContext).viewKey
